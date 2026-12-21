"""Matched station-slot supervision. Validation worlds never enter fitting."""

import numpy as np

from bg.learn.worlds import Settings


def examples(root, seeds, source):
    xs, ys, graphs = [], [], []
    for seed in seeds:
        if Settings(seed).split != "development":
            raise ValueError("training seeds only")
        with np.load(root / str(seed) / source / "slots.npz") as z:
            xs.append(z["x"])
            ys.append(z["y"])
            graphs.append(np.broadcast_to(z["adj"], (len(z["x"]), *z["adj"].shape)))
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(graphs).astype(np.float32)


def fit(root, seeds, source):
    import lightgbm as lgb

    x, y, adj = examples(root, seeds, source)
    model = lgb.train(
        dict(
            objective="regression_l1",
            verbosity=-1,
            num_threads=1,
            learning_rate=0.08,
            num_leaves=31,
            min_data_in_leaf=10,
            seed=100,
        ),
        lgb.Dataset(
            x.reshape(-1, x.shape[-1]),
            label=np.log1p(y.ravel()),
            weight=np.where(y.ravel() > 0, 5.0, 1.0),
        ),
        num_boost_round=120,
    )
    model.save_model(str(root / ("clone.txt" if source == "rule" else "trees.txt")))
    if source == "teacher":
        fit_graph(root, x, y, adj)


def fit_graph(root, x, y, adj):
    """Learn a station embedding, pool neighbour messages, decode log starts."""
    import torch
    from torch import nn

    torch.manual_seed(100)
    torch.set_num_threads(1)
    mu = x.mean((0, 1))
    scale = np.maximum(x.std((0, 1)), 0.01)
    inputs = torch.from_numpy((x - mu) / scale)
    edges = torch.from_numpy(adj)
    target = torch.from_numpy(np.log1p(y).astype(np.float32))
    enc = nn.Linear(x.shape[-1], 32)
    dec = nn.Linear(64, 32)
    head = nn.Linear(32, 1)
    opt = torch.optim.Adam(nn.ModuleList([enc, dec, head]).parameters(), lr=0.004)
    for _ in range(45):
        for ix in torch.randperm(len(x)).split(32):
            h = enc(inputs[ix]).relu()
            out = head(dec(torch.cat([h, edges[ix] @ h], dim=-1)).relu()).squeeze(-1)
            loss = ((out - target[ix]).square() * (1 + 4 * (target[ix] > 0))).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
    arrays = [
        t.detach().numpy() for layer in [enc, dec, head] for t in (layer.weight.T, layer.bias)
    ]
    np.savez(root / "graph.npz", mu, scale, *arrays)


def load(root, name):
    if name in ("clone", "trees"):
        import lightgbm as lgb

        model = lgb.Booster(model_file=str(root / f"{name}.txt"))
        return lambda x, adj: np.expm1(model.predict(x, num_threads=1))
    if name != "graph":
        raise ValueError(name)
    with np.load(root / "graph.npz") as data:
        mu, scale, w, b, v, c, u, d = [data[key] for key in data.files]

    def predict(x, adj):
        h = np.maximum(0, ((x - mu) / scale) @ w + b)
        joined = np.concatenate([h, adj @ h], axis=-1)
        return np.expm1((np.maximum(0, joined @ v + c) @ u + d).ravel())

    return predict
