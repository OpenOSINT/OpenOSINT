import asyncio
import os
import sys
import traceback

from .main import main

exit_code = 0
try:
    asyncio.run(main())
except SystemExit as exc:  # how the Apify SDK ends a run
    exit_code = exc.code if isinstance(exc.code, int) else int(exc.code is not None)
except BaseException:
    traceback.print_exc()
    exit_code = 1

# Not sys.exit(): Python would first wait for request threads that a dripping site can hold forever.
sys.stdout.flush()
sys.stderr.flush()
os._exit(exit_code)
