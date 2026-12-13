"""Worker entrypoint: discovers and runs all workflows in worker.workflows."""
import asyncio

import mistralai.workflows as workflows


async def main() -> None:
    workflow_classes = workflows.discover_all_workflows_in_package("worker.workflows")
    runner = getattr(getattr(workflows, "workflows_client", None), "run_worker", None) or getattr(
        workflows, "run_worker", None
    )
    if runner is None:
        raise RuntimeError("No run_worker entrypoint found in mistralai.workflows SDK")
    await runner(workflow_classes)


if __name__ == "__main__":
    asyncio.run(main())
