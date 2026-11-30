"""Train AE + RUL model for every family (what the weekly retrain in the labels DAG will call, Module 10).
Run:  python -m ml.training.train_all              (about 10-20 minutes on a laptop CPU)"""
from ml.training import train_ae, train_lstm
from schemas.raw_contract import FAMILY_CHANNELS

if __name__ == "__main__":
    for family in FAMILY_CHANNELS:
        train_ae.main(family)
        train_lstm.main(family)
