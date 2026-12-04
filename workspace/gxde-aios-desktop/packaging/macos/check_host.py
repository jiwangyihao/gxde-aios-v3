"""CMake build-host entry point: static managed payload check, never launch Node."""
import argparse
import sys

from verify import inspect_runtime


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root')
    args = parser.parse_args()
    try:
        inspect_runtime(args.root, 'arm64')
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
