from pydantic import BaseModel
from typing import Optional, List, Any


class QuestionIn(BaseModel):
    question_text: str
    question_type: str  # text, rating, multiple_choice, yes_no
    options: Optional[List[str]] = []
    logic_rules: Optional[dict] = {}
    order_index: int = 0
    is_required: bool = False
    # Present when editing an existing question. Sending it back is what
    # keeps the id stable so previously collected answers stay attached.
    question_id: Optional[str] = None


class FormCreate(BaseModel):
    form_name: str
    questions: List[QuestionIn]
    config: Optional[dict] = {}


class FormUpdate(BaseModel):
    form_name: Optional[str] = None
    questions: Optional[List[QuestionIn]] = None
    config: Optional[dict] = None


class SubmissionAnswer(BaseModel):
    question_id: str
    response_text: str


class SubmissionIn(BaseModel):
    answers: List[SubmissionAnswer]
    metadata: Optional[dict] = {}


class AIConfigIn(BaseModel):
    provider: str  # openai, anthropic, openai_compatible
    model: str
    api_key: str
    base_url: Optional[str] = None


class TestConnectionIn(BaseModel):
    provider: str
    model: str
    api_key: str
    base_url: Optional[str] = None