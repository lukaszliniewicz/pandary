from fastapi import HTTPException, status


def assert_expected_version(*, current_version: int, expected_version: int) -> None:
    if current_version == expected_version:
        return
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "version_conflict",
            "expected_version": expected_version,
            "current_version": current_version,
        },
    )
