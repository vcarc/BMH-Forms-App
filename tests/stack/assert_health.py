"""Assert bounded failure/recovery against the real app's internal health route."""

import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

expected = int(sys.argv[1])
deadline = time.monotonic() + 25
last = None
while time.monotonic() < deadline:
    started = time.monotonic()
    try:
        with urlopen("http://127.0.0.1:5000/health", timeout=15) as response:
            last = response.status
    except HTTPError as error:
        last = error.code
    except (URLError, TimeoutError) as error:
        raise AssertionError(
            "Health request hung or disconnected instead of returning a bounded response"
        ) from error
    if last == expected:
        assert time.monotonic() - started < 15
        print(f"Health returned {expected} within its deadline")
        break
    time.sleep(0.25)
else:
    raise AssertionError(f"Expected health {expected}, got {last}")
