"""Train fraud models on PaySim.

nameOrig, nameDest and isFlaggedFraud are excluded by the loader; "type" is one-hot
encoded and balance-error features are engineered in data_loader.Preprocessor.

LEAKAGE NOTE: the balance columns partly leak how the simulator generates fraud.
Run once normally and once with --no-balance, and report both.

Usage: python src\\train_paysim.py [--no-balance] [--sample-every N] [common options]
"""
from train_ulb import parse_args, run


def extra(parser):
    parser.add_argument("--no-balance", action="store_true",
                        help="ablation without balance features; saved as 'paysim_nobalance'")
    parser.add_argument("--sample-every", type=int, default=1,
                        help="keep every Nth row in time order (low-RAM option)")


if __name__ == "__main__":
    args = parse_args("Train PaySim fraud models", extra)
    run("paysim", args, name="paysim_nobalance" if args.no_balance else "paysim",
        use_balances=not args.no_balance, sample_every=max(1, args.sample_every))
