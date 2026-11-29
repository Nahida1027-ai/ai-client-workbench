import sys

if sys.argv[1:]==['--file-worker']:
    from app.file_worker import main
else:
    from app.main import main
if __name__ == '__main__':
    raise SystemExit(main())
