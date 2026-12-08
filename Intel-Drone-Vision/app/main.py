
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import router
from app.core.config import get_model_path
from app.vision.detector import PersonDetector


@asynccontextmanager
async def lifespan(app: FastAPI):

    print("Starting Intel Drone Vision Service...")

    model_path = get_model_path()
    app.state.detector = PersonDetector(str(model_path))

    print("Vision service initialized!")

    yield

    print("Shutting down Vision Service...")


app = FastAPI(
    title="Intel Drone Vision Service",
    description=(
        "YOLO and OpenVINO vision service "
        "for autonomous drone swarms."
    ),
    version="1.0.0",
    lifespan=lifespan
)

app.include_router(router)


@app.get("/health")
def health_check():

    return {
        "status": "healthy",
        "service": "intel-drone-vision"
    }
