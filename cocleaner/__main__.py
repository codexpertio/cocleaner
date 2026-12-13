import os
import sys

if os.name == "nt":
    from cocleaner.windows.app import main
else:
    from cocleaner.cli.main import main

sys.exit(main())
