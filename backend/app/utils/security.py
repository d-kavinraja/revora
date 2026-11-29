import os


def safe_join(base_dir: str, user_path: str) -> str:
    """Safely joins a base directory with a user-provided path.

    Prevents path traversal by resolving the real path and ensuring
    it strictly resides within the base directory.

    Raises ValueError if the path escapes the base directory.
    """
    base_dir = os.path.realpath(base_dir)
    final_path = os.path.realpath(os.path.join(base_dir, user_path))

    try:
        if os.path.commonpath((base_dir, final_path)) != base_dir:
            raise ValueError("Path traversal attempt detected")
    except ValueError:
        raise ValueError("Path traversal attempt detected")

    return final_path
