import uuid
import datetime as dt
from sqlalchemy import (
    Column, String, Integer, Float, Text, DateTime, ForeignKey, Boolean
)
from sqlalchemy.orm import relationship
from database import Base


def gen_id() -> str:
    return uuid.uuid4().hex[:12]


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Form(Base):
    __tablename__ = "forms"
    form_id = Column(String, primary_key=True, default=gen_id)
    form_name = Column(String, nullable=False)
    created_at = Column(DateTime, default=now)
    config_json = Column(Text, default="{}")  # branding, colors, logo, etc.

    questions = relationship("Question", back_populates="form", cascade="all, delete-orphan")
    responses = relationship("Response", back_populates="form", cascade="all, delete-orphan")


class Question(Base):
    __tablename__ = "questions"
    question_id = Column(String, primary_key=True, default=gen_id)
    form_id = Column(String, ForeignKey("forms.form_id"), nullable=False)
    question_text = Column(String, nullable=False)
    question_type = Column(String, nullable=False)  # text, rating, multiple_choice, yes_no
    options_json = Column(Text, default="[]")  # for multiple_choice
    logic_rules = Column(Text, default="{}")   # conditional logic
    order_index = Column(Integer, default=0)
    is_required = Column(Boolean, default=False)
    # Removing a question from the builder archives it instead of deleting it:
    # answers already collected still point here, and orphaning them would
    # silently corrupt response history.
    is_archived = Column(Boolean, default=False)

    form = relationship("Form", back_populates="questions")


class Response(Base):
    __tablename__ = "responses"
    response_id = Column(String, primary_key=True, default=gen_id)
    form_id = Column(String, ForeignKey("forms.form_id"), nullable=False)
    question_id = Column(String, ForeignKey("questions.question_id"), nullable=False)
    response_text = Column(Text)
    timestamp = Column(DateTime, default=now)
    metadata_json = Column(Text, default="{}")  # device type, optional location
    submission_id = Column(String, index=True)  # groups answers from one form submission

    form = relationship("Form", back_populates="responses")
    analysis = relationship("Analysis", back_populates="response", uselist=False, cascade="all, delete-orphan")


class Analysis(Base):
    __tablename__ = "analysis"
    response_id = Column(String, ForeignKey("responses.response_id"), primary_key=True)
    sentiment = Column(String)          # positive / neutral / negative
    sentiment_score = Column(Float)     # -1..1
    emotion = Column(String)
    topics = Column(Text)               # JSON list
    confidence = Column(Float)
    status = Column(String, default="pending")  # pending / complete / failed
    source = Column(String, default="cloud")     # cloud / local
    provider = Column(String)
    model = Column(String)
    error = Column(Text)
    updated_at = Column(DateTime, default=now, onupdate=now)

    response = relationship("Response", back_populates="analysis")


class TrainingExample(Base):
    """
    Permanent log of every cloud AI result, kept independent of `analysis`
    (which can be overwritten by re-analysis). This is the corpus the
    local model is trained on.
    """
    __tablename__ = "training_examples"
    id = Column(String, primary_key=True, default=gen_id)
    response_id = Column(String, ForeignKey("responses.response_id"), nullable=False)
    response_text = Column(Text, nullable=False)
    provider = Column(String)
    model = Column(String)
    provider_output_json = Column(Text)  # raw structured output
    sentiment_label = Column(String)     # normalized label used for training
    created_at = Column(DateTime, default=now)
    used_in_training = Column(Boolean, default=False)


class Settings(Base):
    """Single-row table for app-wide settings (provider config, etc.)."""
    __tablename__ = "settings"
    key = Column(String, primary_key=True)
    value = Column(Text)


class LocalModelMeta(Base):
    """Tracks state of the locally-trained classifier."""
    __tablename__ = "local_model_meta"
    id = Column(Integer, primary_key=True, default=1)
    trained_at = Column(DateTime)
    example_count = Column(Integer, default=0)
    accuracy = Column(Float)
    hybrid_enabled = Column(Boolean, default=False)
    confidence_threshold = Column(Float, default=0.65)