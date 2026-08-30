from langchain_community.document_loaders.pdf import PyPDFLoader
from langchain_text_splitters.character import RecursiveCharacterTextSplitter
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_core.documents import Document
from langchain_community.vectorstores import Chroma
from PIL import Image
import io
import os


def extract_text_from_pdf(path: str) -> tuple:
    """
    Extract the COMPLETE raw text of a text-based PDF — no chunking here.
    This is the single source of truth that both the rule engine and the
    chunking/embedding step are built from.

    Returns:
        (full_text: str, page_count: int)
    """
    loader = PyPDFLoader(path)
    docs = loader.load()  # one Document per PDF page, page metadata attached
    full_text = "\n".join(doc.page_content for doc in docs)
    return full_text, len(docs)


def images_to_text_list(image_list: list):
    """Extract text from PyMuPDF Pixmap objects using Tesseract OCR."""
    import pytesseract

    if os.name == "nt":
        tesseract_path = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        if os.path.exists(tesseract_path):
            pytesseract.pytesseract.tesseract_cmd = tesseract_path

    text = []
    try:
        for pix in image_list:
            # Convert PyMuPDF Pixmap to PIL Image directly via bytes
            img_bytes = pix.tobytes("png")
            img = Image.open(io.BytesIO(img_bytes))
            extracted = pytesseract.image_to_string(img)
            text.append(extracted)
    except Exception as e:
        print(f"Error processing scanned PDF images: {str(e)}")
    return text  # returns List[str]


def extract_text_from_images(image_list: list) -> tuple:
    """
    OCR every page/image and join into ONE complete raw text block — no
    chunking here. Same role as extract_text_from_pdf() but for the
    scanned-PDF / image-upload path.

    Returns:
        (full_text: str, page_count: int)
    """
    text_list = images_to_text_list(image_list)
    full_text = "\n".join(text_list)
    return full_text, len(image_list)


def chunk_text(text: str) -> list:
    """
    Split a complete raw text block into overlapping LangChain Document
    chunks, ready for embedding into ChromaDB. This is deliberately the
    ONLY place chunking happens now — both the typed-PDF path and the
    OCR path extract full text first (see above), then both call this
    same function.
    """
    text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    splits = text_splitter.split_text(text)
    return [Document(page_content=split, metadata={}) for split in splits]


def get_embedding_model():
    """Return the HuggingFace embedding model instance."""
    return HuggingFaceEmbeddings(
        model_name="sentence-transformers/all-MiniLM-L6-v2"
    )


def create_vector_store(chunks, collection_name: str):
    """
    Create a ChromaDB vector store from LangChain Document chunks.
    Args:
        chunks: List[Document] — works for both text and scanned PDFs
        collection_name: unique name per document (e.g. document id)
    """
    embedding_model = get_embedding_model()
    vector_store = Chroma.from_documents(
        documents=chunks,
        embedding=embedding_model,
        collection_name=collection_name,
        persist_directory=os.getenv("CHROMA_PERSIST_DIR", "./chroma_store")  # add this
    )
    #return vector_store
    if vector_store:
        print("document analyzed and stored: ", vector_store)
    
    return vector_store