# Tiny classifier on public digits (#90)

[plan-v1.json](plan-v1.json) fixes the task, arms, metric and decision rule. It was committed
before any row of the dataset was downloaded. **The run has not been made yet.**

The dataset is [Optical Recognition of Handwritten Digits](https://doi.org/10.24432/C50P49)
by E. Alpaydin and C. Kaynak, UCI Machine Learning Repository, CC BY 4.0. No row is stored here.

```sh
cargo build --release --locked -p fzkml-core --bin fzkml-m5-trace
uv run --locked python experiments/s05_digits/run.py DATA_FOLDER --output RUN.json
```

`DATA_FOLDER` holds `optdigits.tra` and `optdigits.tes`.
