"""
Local sentiment classifier trained ONLY on this install's own accumulated
training_examples (per-business, never pooled). Uses classical ML
(TF-IDF + Logistic Regression) rather than a neural model:
- trains in seconds on a laptop CPU
- no GPU, no multi-hundred-MB weights to bundle
- realistic for the low-thousands-of-examples-per-class range this
  app will actually accumulate

Once trained, `hybrid_predict` runs local first and only calls the
cloud provider when local confidence is below threshold.
"""
import os
import json
import pickle
import datetime as dt
from sqlalchemy.orm import Session

import models
from database import get_app_dir

MODEL_PATH = os.path.join(get_app_dir(), "local_sentiment_model.pkl")
MIN_EXAMPLES_TO_TRAIN = 50          # floor so an accuracy number is meaningful
MIN_EXAMPLES_PER_CLASS = 10
RECOMMENDED_EXAMPLES_PER_CLASS = 1000  # surfaced in UI as a maturity target


class LocalModelNotReady(Exception):
    pass


def training_readiness(db: Session) -> dict:
    """Returns counts used to drive the 'Local AI: 340/1000 examples' UI."""
    rows = db.query(models.TrainingExample).all()
    counts = {"positive": 0, "neutral": 0, "negative": 0}
    for r in rows:
        if r.sentiment_label in counts:
            counts[r.sentiment_label] += 1
    total = sum(counts.values())
    min_class = min(counts.values()) if counts else 0
    return {
        "counts": counts,
        "total": total,
        "min_class_count": min_class,
        "can_train": total >= MIN_EXAMPLES_TO_TRAIN and min_class >= MIN_EXAMPLES_PER_CLASS,
        "recommended_per_class": RECOMMENDED_EXAMPLES_PER_CLASS,
    }


def train(db: Session) -> dict:
    # Imported here, not at module scope: scikit-learn costs several seconds
    # (minutes on a cold disk) to import, and training is a rare, explicit
    # action. Keeping it lazy means app startup doesn't pay for it.
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import train_test_split
    from sklearn.metrics import accuracy_score

    readiness = training_readiness(db)
    if not readiness["can_train"]:
        raise LocalModelNotReady(
            f"Need at least {MIN_EXAMPLES_TO_TRAIN} examples "
            f"({MIN_EXAMPLES_PER_CLASS}+ per class) to train. "
            f"Currently have {readiness['total']} "
            f"(smallest class: {readiness['min_class_count']})."
        )

    rows = db.query(models.TrainingExample).all()
    texts = [r.response_text for r in rows]
    labels = [r.sentiment_label for r in rows]

    X_train, X_test, y_train, y_test = train_test_split(
        texts, labels, test_size=0.2, random_state=42, stratify=labels
    )

    vectorizer = TfidfVectorizer(max_features=5000, ngram_range=(1, 2), min_df=1)
    X_train_vec = vectorizer.fit_transform(X_train)
    X_test_vec = vectorizer.transform(X_test)

    clf = LogisticRegression(max_iter=1000, class_weight="balanced")
    clf.fit(X_train_vec, y_train)

    accuracy = accuracy_score(y_test, clf.predict(X_test_vec))

    with open(MODEL_PATH, "wb") as f:
        pickle.dump({"vectorizer": vectorizer, "classifier": clf}, f)

    for r in rows:
        r.used_in_training = True

    meta = db.get(models.LocalModelMeta, 1)
    if not meta:
        meta = models.LocalModelMeta(id=1)
        db.add(meta)
    meta.trained_at = dt.datetime.now(dt.UTC)
    meta.example_count = len(rows)
    meta.accuracy = float(accuracy)
    db.commit()

    return {"accuracy": accuracy, "example_count": len(rows)}


def is_trained() -> bool:
    return os.path.exists(MODEL_PATH)


def predict(text: str) -> dict:
    if not is_trained():
        raise LocalModelNotReady("Local model has not been trained yet.")
    with open(MODEL_PATH, "rb") as f:
        bundle = pickle.load(f)
    vec, clf = bundle["vectorizer"], bundle["classifier"]
    X = vec.transform([text])
    proba = clf.predict_proba(X)[0]
    classes = clf.classes_
    best_idx = proba.argmax()
    label = classes[best_idx]
    confidence = float(proba[best_idx])
    score_map = {"positive": 1.0, "neutral": 0.0, "negative": -1.0}
    return {
        "sentiment": label,
        "sentiment_score": score_map.get(label, 0.0),
        "emotion": None,      # classical model doesn't predict emotion/topics
        "topics": [],
        "confidence": confidence,
        "source": "local",
    }
