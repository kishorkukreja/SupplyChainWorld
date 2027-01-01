"""The v0.9 world server for any v1 case (the v0.9 cases and the replacement). Same server as `world_mcp_v9`; only the fixture lookup is wider."""
import argparse
import sys

from . import v1_cases
from . import world_mcp_v9 as w9


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--dir', required=True)
    a = ap.parse_args(argv)
    w9.serve(w9.WorldSessionV9(v1_cases.fixture_by_id(a.fixture), a.dir), sys.stdin, sys.stdout)


if __name__ == '__main__':
    main()
