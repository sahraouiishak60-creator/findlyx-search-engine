
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(
    title="FINDLYX Search API",
    description="The community search engine API",
    version="0.1.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Temporary sample data.
# We will replace this with a real web index later.
documents = [
    {
        "title": "Welcome to FINDLYX",
        "url": "https://github.com/sahraouiishak60-creator/findlyx-search-engine",
        "description": "The community project building FINDLYX."
    },
    {
        "title": "Python Programming",
        "url": "https://www.python.org/",
        "description": "Official Python programming language website."
    },
    {
        "title": "Open Source Software",
        "url": "https://opensource.org/",
        "description": "Information about open source software."
    }
]

class SearchRequest(BaseModel):
    query: str

@app.get("/")
def home():
    return {
        "project": "FINDLYX",
        "status": "running",
        "version": "0.1.0"
    }

@app.get("/health")
def health():
    return {"status": "healthy"}

@app.post("/search")
def search(request: SearchRequest):
    query = request.query.strip().lower()

    if not query:
        return {"query": query, "total": 0, "results": []}

    results = []

    for document in documents:
        searchable = (
            document["title"] + " " +
            document["description"] + " " +
            document["url"]
        ).lower()

        if query in searchable:
            results.append(document)

    return {
        "query": request.query,
        "total": len(results),
        "results": results
    }
