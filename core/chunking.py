from langchain_community.document_loaders.pdf import PyPDFLoader
from langchain_text_splitters.character import RecursiveCharacterTextSplitter
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_core.documents import Document
from langchain_community.vectorstores import Chroma
import pytesseract
from PIL import Image
import io
import os


def text_pdf_to_chunks(path):
    """Convert a text-based PDF to chunks."""
    loader = PyPDFLoader(path)
    docs = loader.load()
    text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    chunks = text_splitter.split_documents(docs)
    return chunks  # returns List[Document]


def images_to_text_list(image_list: list):
    """Extract text from PyMuPDF Pixmap objects using Tesseract OCR."""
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


def images_text_to_chunks(text_list: list):
    """Convert OCR text strings to LangChain Document chunks."""
    text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    all_chunks = []
    for i, text in enumerate(text_list):
        # Wrap each split into a Document so everything downstream is consistent
        splits = text_splitter.split_text(text)
        for split in splits:
            all_chunks.append(Document(page_content=split, metadata={"page": i}))
    return all_chunks  # returns List[Document] — same type as text_pdf_to_chunks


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