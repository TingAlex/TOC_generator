import argparse
from tocgen.library_api import create_server


def main():
    parser = argparse.ArgumentParser(description='按需书库服务')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    if args.port == 8765:
        parser.error('8765 保留给外部审核台，请使用 8766 或其他端口')
    with create_server(args.host, args.port) as server:
        print(f'书库服务：http://{args.host}:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
