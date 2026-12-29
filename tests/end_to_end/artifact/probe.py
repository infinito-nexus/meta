"""Args:
    folder: the artifact this writes and opens the way the service opens every one.
"""

import os
import sys

import artifacts

report = os.path.join(sys.argv[1], "report")
os.makedirs(report)
with open(os.path.join(report, "page.html"), "w", encoding="utf-8") as page:
    page.write("probe")
artifacts._readable(sys.argv[1])
