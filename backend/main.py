app = FastAPI(
    title="FINDLYX Search API",
    description="The community search engine API",
    version="0.2.0",
    telemetry={
        "tracing": False,
        "metrics": False,
        "logs": False
    }
)
