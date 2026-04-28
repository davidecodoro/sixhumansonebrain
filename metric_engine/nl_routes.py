"""
NL query and Panel endpoints — appended to main API.
Kept in a separate file to avoid circular imports.
"""

from __future__ import annotations
from dotenv import load_dotenv
load_dotenv()
from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()

_nl_agent = None


def _get_agent():
    global _nl_agent
    if _nl_agent is None:
        from nl_query.agent import NLQueryAgent
        _nl_agent = NLQueryAgent()
    return _nl_agent


class NLRequest(BaseModel):
    question: str


class NLResponse(BaseModel):
    question: str
    answer: str
    refused: bool = False


@router.post("/nl/query", response_model=NLResponse)
def nl_query(req: NLRequest):
    agent = _get_agent()
    answer = agent.query(req.question)
    refused = any(kw in answer.lower() for kw in ["i can't", "cannot", "not available", "refuse", "daily granularity"])
    return NLResponse(question=req.question, answer=answer, refused=refused)


@router.post("/nl/reset")
def nl_reset():
    agent = _get_agent()
    agent.reset()
    return {"status": "context cleared"}


@router.get("/panel/explain")
def panel_explain(period1: str, period2: str):
    from panel.agents import explain_variance
    return explain_variance(period1, period2)
