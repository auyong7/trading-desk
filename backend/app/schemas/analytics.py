from pydantic import BaseModel, Field


class PostMortemRequest(BaseModel):
    notes: str | None = Field(default=None, max_length=4000)
