import os
from contextlib import asynccontextmanager
from typing import Literal

import anvil_sdk as anvil
from fastapi import FastAPI
from pydantic import BaseModel

FAQ = {
    "refund": "Refunds return to your original payment method in 5-7 business days.",
    "shipping": "Standard shipping takes 3-5 business days; express arrives next day.",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if api_key := os.getenv("ANVIL_API_KEY"):
        anvil.init(api_key=api_key, base_url=os.getenv("ANVIL_BASE_URL", "http://localhost:8000"))
    try:
        yield
    finally:
        anvil.shutdown()


app = FastAPI(title="Anvil Minimal FastAPI Example", lifespan=lifespan)


class AskRequest(BaseModel):
    question: str


class FeedbackRequest(BaseModel):
    trace_id: str
    rating: Literal[-1, 1]
    comment: str | None = None
    user_ref: str | None = None


@anvil.observe(name="ask", type="chain")
def answer_question(question: str) -> dict[str, str | None]:
    with anvil.span("retrieve", type="retrieval", input=question) as s:
        s.output = [v for k, v in FAQ.items() if k in question.lower()]
    with anvil.span("generate", type="llm", input={"question": question, "docs": s.output}) as g:
        g.output = s.output[0] if s.output else "No matching answer in the local mock FAQ."
    return {"answer": g.output, "trace_id": t.id if (t := anvil.current_trace()) else None}


@app.post("/ask")
def ask(req: AskRequest) -> dict[str, str | None]:
    return answer_question(req.question)


@app.post("/feedback")
def feedback(req: FeedbackRequest) -> dict[str, str | int]:
    status = "submitted" if anvil.get_client() is not None else "disabled"
    if status == "submitted":
        anvil.feedback(req.trace_id, req.rating, comment=req.comment, user_ref=req.user_ref)
    return {"status": status, "trace_id": req.trace_id, "rating": req.rating}
