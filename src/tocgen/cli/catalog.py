import argparse
import json
from tocgen import catalog


def main():
    parser = argparse.ArgumentParser(description='书目画像')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('sync')
    sub.add_parser('show').add_argument('book', nargs='?')
    args = parser.parse_args()
    data = catalog.sync_catalog() if args.command == 'sync' else catalog.load_catalog()
    print(json.dumps(data['books'][args.book] if getattr(args, 'book', None) else data, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
