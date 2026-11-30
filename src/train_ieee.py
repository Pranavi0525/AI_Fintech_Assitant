"""Train fraud models on IEEE-CIS.

The loader left-joins identity onto transactions. data_loader.Preprocessor drops
very sparse columns and label/frequency encodes categoricals, all fitted on the
training split. XGBoost and LightGBM receive NaN and handle it natively.

Usage: python src\\train_ieee.py [--sample-every N] [common options]
"""
from train_ulb import parse_args, run


def extra(parser):
    parser.add_argument("--sample-every", type=int, default=1,
                        help="keep every Nth row in time order (low-RAM option; the full "
                             "file is still loaded once)")


if __name__ == "__main__":
    args = parse_args("Train IEEE-CIS fraud models", extra)
    run("ieee", args, sample_every=max(1, args.sample_every))
