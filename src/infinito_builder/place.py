import traceback
from pathlib import Path


def place(exc):
    """
    Args:
        exc: an error that was raised.

    Returns:
        Its kind and its place in the code, without its text, which can hold
        what a visitor has sent.
    """
    last = traceback.extract_tb(exc.__traceback__)[-1]
    return f"{type(exc).__name__} at {Path(last.filename).name}:{last.lineno}"
