"""Offline action values and local explanations. No simulated world imports."""

import json
from dataclasses import dataclass
from math import prod

import numpy as np

from bg.common.config import load_params
from bg.learn.dataset import FEATURES, NODE
from bg.learn.expert import ACTIONS, HOLD, START
from bg.learn.worlds import Settings


@dataclass
class Batch:
    x: np.ndarray
    nodes: np.ndarray
    targets: np.ndarray

    def take(self, index):
        return Batch(self.x[index], self.nodes[index], self.targets[index])


def read(folder, split, rng=None):
    import pandas as pd

    meta = json.loads((folder / "dataset.json").read_text())
    cfg = Settings(**meta["settings"])
    if split != cfg.split or meta["split"] != split or folder.name != f"seed={cfg.seed}":
        raise ValueError("wrong seed partition")
    df = pd.read_parquet(folder / "decisions.parquet")
    df = df[df.complete]
    if rng is not None:
        # Cap CPU use without selecting on outcomes. Draw once for both candidates.
        df = df.iloc[rng.choice(len(df), min(len(df), 40000), replace=False)]
    targets = np.stack([df[[a + "_wear", a + "_out"]].values for a in ACTIONS], axis=1)
    with np.load(folder / "graphs.npz") as g:
        nodes = g["nodes"][df.graph.to_numpy()]
    return Batch(df[list(FEATURES)].to_numpy(np.float32), nodes, targets.astype(np.float32))


def training(folders):
    rng = np.random.default_rng(100)
    batches = [read(f, "development", rng) for f in folders]
    return Batch(
        *(np.concatenate([getattr(b, k) for b in batches]) for k in ("x", "nodes", "targets"))
    )


def cost(wear):
    p = load_params()
    return wear * p("ledger.money.pack_cost_rupees") / (100 - p("ledger.money.eol_soh_pct"))


def choose(values, ready, p90):
    """A tie favours starting. Never accept increased predicted service risk."""
    wear = values[:, :, 0]
    risk = values[:, :, 1]
    delay = (risk[:, HOLD] <= risk[:, START]) & (cost(wear[:, HOLD]) < cost(wear[:, START]))
    return np.where(delay & (ready >= p90 + 2), HOLD, START)


def flatten(x, nodes):
    return np.concatenate([x, nodes.reshape(len(x), -1)], axis=1)


class Trees:
    def save(self, path):
        path.write_text(
            json.dumps(
                [head if isinstance(head, float) else head.model_to_string() for head in self.heads]
            )
        )

    @classmethod
    def load(cls, path):
        import lightgbm as lgb

        model = cls()
        model.heads = [
            lgb.Booster(model_str=head) if isinstance(head, str) else float(head)
            for head in json.loads(path.read_text())
        ]
        return model

    def fit(self, batch):
        import lightgbm as lgb

        x = flatten(batch.x, batch.nodes)
        self.heads = []
        for a in range(len(ACTIONS)):
            for h in range(2):
                y = batch.targets[:, a, h]
                m = np.isfinite(y)
                if np.unique(y[m]).size == 1:
                    self.heads.append(float(y[m][0]))
                    continue
                data = lgb.Dataset(x[m], label=y[m])
                self.heads.append(
                    lgb.train(
                        dict(
                            objective="binary" if h else "regression",
                            num_leaves=15,
                            min_data_in_leaf=40,
                            learning_rate=0.1,
                            verbosity=-1,
                            num_threads=2,
                            seed=100,
                            deterministic=True,
                            force_col_wise=True,
                        ),
                        data,
                        num_boost_round=60,
                    )
                )
        return self

    def predict(self, x, nodes, explain=False):
        flat = flatten(x, nodes)
        out = []
        importance = np.zeros_like(flat)
        for k, head in enumerate(self.heads):
            if isinstance(head, float):
                out.append(np.full(len(x), head))
                continue
            out.append(head.predict(flat, num_threads=1))
            if explain and k < 4:
                contrib = head.predict(flat, pred_contrib=True, num_threads=1)[:, :-1]
                # Normalize within each head before summing absolute local effects.
                importance += np.abs(contrib) / np.maximum(
                    np.abs(contrib).sum(1, keepdims=True), 1e-12
                )
        scores = np.maximum(np.stack(out, axis=1).reshape(len(x), 3, 2), 0)
        return scores, importance


def graph_net(output_shape=(3, 2)):
    import torch
    from torch import nn
    from torch_geometric.nn import MessagePassing

    class Neighbours(MessagePassing):
        def __init__(self):
            super().__init__(aggr="add")
            self.encoder = nn.Sequential(nn.Linear(len(NODE), 12), nn.SiLU(), nn.Linear(12, 8))

        def forward(self, nodes):
            # Directed star. Every destination is the deciding station.
            n, k, _ = nodes.shape
            source = torch.arange(n * k, device=nodes.device)
            edges = torch.stack([source, source // k])
            weight = (nodes.abs().sum(2) > 0) * (1 + nodes[:, :, 5]) / (1 + nodes[:, :, 4])
            msg = self.encoder(nodes) * weight.unsqueeze(2)
            return self.propagate(edges, x=msg.flatten(0, 1), size=(n * k, n))

    class Graph(nn.Module):
        def __init__(self):
            super().__init__()
            self.layer = Neighbours()
            self.readout = nn.Sequential(
                nn.Linear(len(FEATURES) + 8, 48),
                nn.SiLU(),
                nn.Linear(48, 32),
                nn.SiLU(),
                nn.Linear(32, prod(output_shape)),
            )

        def forward(self, x, nodes):
            return self.readout(torch.cat((x, self.layer(nodes)), dim=1)).reshape(-1, *output_shape)

    return Graph()


class GraphValues:
    scale = np.array([1, 100, 50, 100, 5, 1], np.float32)

    def fit(self, batch):
        import torch
        from torch.nn import functional as F

        torch.manual_seed(100)
        torch.set_num_threads(2)
        self.model = graph_net()
        self.mean = batch.x.mean(0)
        self.std = np.maximum(batch.x.std(0), 1e-4)
        x = torch.from_numpy((batch.x - self.mean) / self.std)
        nodes = torch.from_numpy(batch.nodes / self.scale)
        y = torch.from_numpy(batch.targets)
        valid = y[:, :, 0].isfinite()
        wear = torch.log1p(y[:, :, 0].nan_to_num() * 1000)
        risk = y[:, :, 1].nan_to_num()
        opt = torch.optim.AdamW(self.model.parameters(), lr=0.004)
        for _ in range(15):
            for i in torch.randperm(len(x)).split(2048):
                pred = self.model(x[i], nodes[i])
                loss = F.smooth_l1_loss(
                    pred[:, :, 0], wear[i], reduction="none"
                ) + F.binary_cross_entropy_with_logits(pred[:, :, 1], risk[i], reduction="none")
                opt.zero_grad()
                loss[valid[i]].mean().backward()
                opt.step()
        self.model.eval()
        return self

    def predict(self, x, nodes, explain=False):
        import torch

        with torch.set_grad_enabled(explain):
            features = torch.from_numpy((x - self.mean) / self.std).requires_grad_(explain)
            neighbours = torch.from_numpy(nodes / self.scale).requires_grad_(explain)
            raw = self.model(features, neighbours)
            score = torch.stack(
                (torch.expm1(raw[:, :, 0]).clamp_min(0) / 1000, raw[:, :, 1].sigmoid()), dim=2
            )
            importance = None
            if explain:
                # Gradient times input for the hold-versus-start wear and risk margins.
                imp = []
                for h in range(2):
                    dx, dn = torch.autograd.grad(
                        (raw[:, HOLD, h] - raw[:, START, h]).sum(),
                        (features, neighbours),
                        retain_graph=h == 0,
                    )
                    c = flatten(
                        (dx * features).detach().numpy(), (dn * neighbours).detach().numpy()
                    )
                    imp.append(np.abs(c) / np.maximum(np.abs(c).sum(1, keepdims=True), 1e-12))
                importance = sum(imp)
        return score.detach().numpy(), importance


def explain(importance, names):
    """Return ranked inputs with a score, preserving node labels outside the predictor."""
    out = []
    for row, ids in zip(importance, names, strict=True):
        f = row[: len(FEATURES)]
        n = row[len(FEATURES) :].reshape(-1, len(NODE)).sum(1)
        out.append(
            dict(
                inputs={FEATURES[i]: float(f[i]) for i in np.argsort(-f)[:3] if f[i] > 0},
                neighbours={
                    str(ids[i]): float(n[i]) for i in np.argsort(-n)[:3] if ids[i] and n[i] > 0
                },
            )
        )
    return out
