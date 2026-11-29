import argparse
from importlib.metadata import version


def main() -> None:
    parser = argparse.ArgumentParser(prog="plyforge-worker")
    parser.add_argument("--version", action="version", version=version("plyforge-worker"))
    parser.parse_args()
    parser.exit(1, "plyforge-worker: not implemented yet\n")
