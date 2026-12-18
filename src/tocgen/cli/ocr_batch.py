"""Command line entry for the isolated PaddleOCR-VL batch."""
import argparse
from tocgen.ocr_batch import run_batch


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--priority-topic',default='')
    parser.add_argument('--priority-books',default='')
    parser.add_argument('--only-priority',action='store_true')
    parser.add_argument('--chunk-size',type=int,default=20)
    parser.add_argument('--dpi',type=int,default=150)
    parser.add_argument('--engine',choices=('structure','vl'),default='structure')
    parser.add_argument('--page-timeout',type=int,default=180)
    parser.add_argument('--max-pages',type=int)
    parser.add_argument('--force',action='store_true')
    run_batch(**vars(parser.parse_args(argv)))


if __name__ == '__main__':
    main()
