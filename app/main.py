from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.brands import BRANDS
from app.routers import auth, ledger


FRONTEND = Path(__file__).resolve().parents[1] / "frontend"
app = FastAPI(title="Personal Subscription Tracker", version="1.0")
app.include_router(auth.router)
app.include_router(ledger.router)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Pydantic also supplies the rejected input. Return only what the form needs.
    details = [
        {key: error[key] for key in ("loc", "type", "msg")}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": details})


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(FRONTEND / "index.html")


app.mount("/assets", StaticFiles(directory=FRONTEND), name="assets")
app.mount("/brands", StaticFiles(directory=BRANDS), name="brands")
