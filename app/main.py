"""
Main root file for running the project DocuMind

"""
import os
from dotenv import load_dotenv

load_dotenv()  # This must run before anything else

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from routers.documents import router as document_router
from routers.auth import router as auth_router
from routers.analysis import router as analysis_router
from routers.chat import router as chat_router
from routers.extract import router as extract_router
from routers.billing import router as billing_router

documind = FastAPI(
    title="DocuMind",
    description="AI Document Analysis for Indian CAs",
    version="1.0.0"
)

documind.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@documind.get("/")
async def root():
    """
    Root endpoint for the API.

    Returns:
        dict: A welcome message.
    """
    return {"message": "Welcome to DocuMind API!"}

documind.include_router(document_router)
documind.include_router(auth_router)
documind.include_router(analysis_router)
documind.include_router(chat_router)
documind.include_router(extract_router)
documind.include_router(billing_router)




