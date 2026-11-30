from typing import Literal

from pydantic import BaseModel, Field


class SearchPreferences(BaseModel):
    roles: list[str] = ["AI Engineer", "Generative AI Engineer", "Machine Learning Engineer", "AI Agent Developer", "Python Developer", "Backend Engineer", "Software Engineer", "Full-Stack Engineer", "Forward Deployed Engineer", "Data Engineer", "Data Scientist", "Applied AI Engineer", "LLM Engineer", "RAG Engineer"]
    locations: list[str] = ["Bengaluru", "Chennai", "Remote India"]
    additional_locations: list[str] = []
    employment_types: list[str] = ["full_time", "internship", "contract"]
    experience_levels: list[str] = ["fresher", "entry-level", "0-1 years", "0-2 years", "0-3 years"]
    skills: list[str] = ["Python", "SQL", "JavaScript", "TypeScript", "React", "FastAPI", "REST APIs", "Machine Learning", "Deep Learning", "PyTorch", "TensorFlow", "LLMs", "RAG", "AI Agents", "LangChain", "LangGraph", "FAISS", "Whisper", "Docker", "Git"]
    posted_within_hours: int = Field(default=72, ge=1)

    posted_within_days: Literal[3, 7, 14, 30] = 3
    page_size: int = Field(default=10, ge=1, le=100)
    max_pages: int = Field(default=1, ge=1, le=20)
    detail_concurrency: int = Field(default=2, ge=1, le=4)
    detail_refresh_hours: int = Field(default=72, ge=0, le=8760)
    seniority: list[Literal["intern", "junior"]] = ["intern", "junior"]
