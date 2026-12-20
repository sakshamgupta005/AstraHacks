"""Build datasets only for clusters with an independently checked teacher plan."""

import sys
from pathlib import Path

from bg.learn.dataset import build

if __name__ == "__main__":
    for path in sys.argv[1:]:
        build(Path(path))
