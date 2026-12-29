"""HTTP API. Message text is never logged, stored or echoed in an error."""

import logging
from collections import Counter
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from redactor.engine import Redactor

# Made-up messages for /ready, one per language model, and what masking must turn them into.
READY_CHECKS = {
    "My name is Maria Lopez, call 212-555-0147, ssn 219-09-9999":
        "My name is [NAME], call [PHONE], ssn [SSN]",
    "Hola, me llamo Maria Lopez y mi telefono es 212-555-0147":
        "Hola, me llamo [NAME] y mi telefono es [PHONE]",
}

logging.basicConfig(level=logging.INFO)
logging.getLogger("presidio-analyzer").setLevel(logging.ERROR)
log = logging.getLogger("redactor")


@asynccontextmanager
async def lifespan(app):
    app.state.redactor = Redactor()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class RedactRequest(BaseModel):
    text: str = Field(max_length=5000)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    # FastAPI's default reply repeats the submitted value.
    return JSONResponse({"error": "invalid request"}, status_code=422)


@app.get("/health")
def health():
    """Is the process responding? If not, restart it."""
    return {"status": "ok"}


@app.get("/ready")
def ready():
    """Can it still mask? If not, stop sending it messages. The reply never says why."""
    try:
        for text, masked in READY_CHECKS.items():
            texts, _ = app.state.redactor.redact(text, keep={"ready": set()})
            if texts["ready"] != masked:
                raise RuntimeError("sample not masked")
    except Exception as exc:
        log.error("not ready: %s", type(exc).__name__)
        return JSONResponse({"status": "not ready"}, status_code=503)
    return {"status": "ready"}


@app.post("/redact")
def redact(body: RedactRequest):
    try:
        texts, spans = app.state.redactor.redact(body.text)
    except Exception as exc:
        # No traceback: it could contain the message.
        log.error("redaction failed: %s", type(exc).__name__)
        return JSONResponse({"error": "redaction failed"}, status_code=500)
    log.info("redacted %s", dict(Counter(label for _, _, label in spans)))
    return {
        "texts": texts,
        "detections": [{"type": t, "start": s, "end": e} for s, e, t in spans],
    }
