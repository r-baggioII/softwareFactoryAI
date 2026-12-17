import uvicorn

from sfai_git_proxy.app import create_app


def main() -> None:
    uvicorn.run(create_app(), host="0.0.0.0", port=8080)  # noqa: S104  # inside its container
