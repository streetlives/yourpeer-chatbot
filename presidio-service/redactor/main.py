"""HTTP API. Message text is never logged, stored or echoed in an error."""

import logging
from collections import Counter
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from redactor.engine import Redactor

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
    return {"status": "ok"}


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
