"""
In this file we will declare the extra helper functions that will help us in the extra work of 
the complete project

"""

import fitz
import mimetypes
import pytesseract
import platform

if platform.system() == "Windows":
    pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"


def is_scanned_pdf(file_path: str) -> bool:
    """
    Check if a PDF file is scanned (contains images instead of text), Typed PDF, JPG image or PNG image.

    Args:
        file_path (str): The path to the PDF file.
    """
    
    mime_type, _ = mimetypes.guess_type(file_path)
    
    if mime_type:
        mime_type = mime_type.lower()
        
    if mime_type in ["image/jpeg", "image/jpg"]:
        return "jpg"
    elif mime_type == "image/png":
        return "png"
    elif mime_type == "application/pdf" or file_path.lower().endswith(".pdf"):
        try: 
            with fitz.open(file_path) as doc:
                for page_num in range(len(doc)):
                    page = doc[page_num]

                    text = page.get_text().strip()
                    if text:
                        return False
                return True
        except Exception as e:
            print(f"Error checking if PDF is scanned: {str(e)}")
            return False
    


def scanned_pdf_to_image(file_path):
    """
    Convert a scanned PDF to images.

    Args:
        file_path (str): The path to the scanned PDF file.
    """
    
    if is_scanned_pdf(file_path) in ["jpg", "png", "jpeg"]:
        import fitz
        img = fitz.open(file_path)  # fitz can open images too
        pix = img[0].get_pixmap()
        return [pix]
    
    try:
        with fitz.open(file_path) as doc:
            images = []
            for page_num in range(len(doc)):
                page = doc[page_num]
                pix = page.get_pixmap()
                images.append(pix)
            return images
    except Exception as e:
        print(f"Error converting scanned PDF to images: {str(e)}")
        return []