"""Phát hiện bất thường bằng autoencoder (không cần nhãn).

Ý tưởng: model học "máy chạy bình thường trông thế nào" từ dữ liệu ml_. Cửa sổ 60 s nào
model tái tạo kém (sai số lớn) thì coi là bất thường; cột có sai số lớn nhất là tín hiệu nghi lỗi.

Dùng:
    from strike_machine.analytics import anomaly as an
    df = an.load_days(an.find_files())
    det = an.train(df)                       # train + hiệu chỉnh ngưỡng
    det.save("models/ae_v1")
    det = an.Detector.load("models/ae_v1")
    res = det.score(an.load_days([Path(".../ml_20261218.csv")]))   # DataFrame: start, score, anomaly, top_feature
"""
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from strike_machine.data.ai_writer import ML_1S_RE

ROOT = Path("D:/SM_PRD/AI_Training_Data")
WIN = 60            # số giây / cửa sổ
STEP = 10           # bước trượt khi train
STD_FLOOR = 0.05    # sàn độ lệch chuẩn: cột gần hằng số không bị phóng đại
CLIP = 10.0         # giới hạn z-score
GROUPS = ("P1", "P2", "P3")


# ── đọc dữ liệu ──
def find_files(root=ROOT) -> list:
    """Chỉ file 1 giây (ml_YYYYMMDD[_vN].csv[.gz]); "ml_*.csv" khớp nhầm cả ml_200ms_ / ml_100ms_."""
    files = [*Path(root).glob("Data_*/data_ml_*/ml_*.csv"), *Path(root).glob("Data_*/data_ml_*/ml_*.csv.gz")]
    return sorted(f for f in files if ML_1S_RE.match(f.name))


def load_days(files) -> pd.DataFrame:
    dfs = []
    for f in files:
        d = pd.read_csv(f, dtype={"Alarm_Info": str})
        dfs.append(pd.concat([d, pd.Series(Path(f).stem[3:11], index=d.index, name="day")], axis=1))
    df = pd.concat(dfs, ignore_index=True)
    df["Time."] = pd.to_datetime(df["Time."])
    return df.sort_values("Time.").reset_index(drop=True)


# ── đặc trưng: độ lệch PV - SV (nhiệt) / tỉ lệ PV / SV (áp suất) để không phụ thuộc công thức ──
def make_features(df: pd.DataFrame) -> pd.DataFrame:
    f = {}
    for p in GROUPS:
        for k in (1, 2, 3):
            f[f"{p}_dT{k}"] = df[f"{p}_Current_Temp{k}"] - df[f"{p}_TemperatureSetting"]
        # áp suất dao động 0 -> SV mỗi chu kỳ: chia cho SV để công thức 1 bar và 2.45 bar cùng thang
        # nhóm không dùng (SV = 0) -> 0; NaN chỉ khi mất dữ liệu thật
        sv = df[f"{p}_PressureSetting"]
        unused = sv <= 0.1
        p_set = sv.where(~unused, 1.0)
        f[f"{p}_rP"] = (df[f"{p}_Current_PressureHose"] / p_set).mask(unused, 0.0)
        f[f"{p}_rITV"] = ((df[f"{p}_Current_PressureITV"] - df[f"{p}_Current_PressureHose"]) / p_set).mask(unused, 0.0)
        f[f"{p}_dHeater"] = df[f"{p}_Current_TempHeater"] - df[f"{p}_TempLimitHeater"]
    f["T0_dT"] = df["T0_Current_Temp"] - df["T0_TemperatureSetting"]
    elec = [c for c in df if c.startswith(("V_", "I_", "P_A_", "P_B_", "P_C_", "P_total_", "PF_", "Hz_"))]
    bits = [c for c in df if c.startswith("Out_") or c.endswith(("_Start_Heat", "_Start_Pressure", "_Start_Oil"))]
    return pd.concat([pd.DataFrame(f, index=df.index), df[elec + bits].astype("float64")], axis=1)


def _segments(df: pd.DataFrame, feat: pd.DataFrame):
    """bad: dòng không dùng được (thiếu dữ liệu / máy không chạy); seg: id đoạn liên tục."""
    bad = feat.isna().any(axis=1) | (df["START"] != 1)
    gap = df["Time."].diff().dt.total_seconds().fillna(1) > 2
    return bad, (gap | bad).cumsum()


def _windows(X, df, bad, seg, mask, step):
    out, starts = [], []
    m = mask & ~bad
    for _, idx in df.index[m].to_series().groupby(seg[m]):
        idx = idx.to_numpy()
        for s in range(0, len(idx) - WIN + 1, step):
            out.append(X[idx[s:s + WIN]])
            starts.append(idx[s])
    if not out:
        return np.empty((0, WIN, X.shape[1]), "float32"), np.empty(0, int)
    return np.stack(out), np.array(starts)


def build_model(n_features: int):
    from keras import Model, layers
    inp = layers.Input((WIN, n_features))
    x = layers.Conv1D(64, 5, padding="same", activation="relu")(inp)
    x = layers.MaxPooling1D(2)(x)
    x = layers.Conv1D(32, 5, padding="same", activation="relu")(x)
    x = layers.MaxPooling1D(2)(x)                                   # nút thắt: 15 × 32
    x = layers.Conv1D(32, 5, padding="same", activation="relu")(x)
    x = layers.UpSampling1D(2)(x)
    x = layers.Conv1D(64, 5, padding="same", activation="relu")(x)
    x = layers.UpSampling1D(2)(x)
    model = Model(inp, layers.Conv1D(n_features, 5, padding="same")(x))
    model.compile("adam", "mse")
    return model


# ── bộ phát hiện ──
@dataclass
class Detector:
    model: object
    features: list
    mean: np.ndarray
    std: np.ndarray
    thr_f: np.ndarray          # ngưỡng sai số từng cột (99.5% trên val)
    score_thr: float           # ngưỡng điểm tổng (99.5% trên val)

    def transform(self, feat: pd.DataFrame) -> np.ndarray:
        return ((feat[self.features].to_numpy() - self.mean) / self.std).clip(-CLIP, CLIP).astype("float32")

    def feature_errors(self, Xw: np.ndarray) -> np.ndarray:
        """(cửa sổ, cột): sai số tái tạo / ngưỡng của cột."""
        rec = self.model.predict(Xw, verbose=0, batch_size=256)
        return ((rec - Xw) ** 2).mean(axis=1) / self.thr_f

    def score(self, df: pd.DataFrame, step: int = WIN // 2) -> pd.DataFrame:
        feat = make_features(df)
        bad, seg = _segments(df, feat)
        Xw, starts = _windows(self.transform(feat.fillna(0)), df, bad, seg, pd.Series(True, df.index), step)
        if not len(Xw):
            return pd.DataFrame(columns=["start", "end", "score", "anomaly", "top_feature"])
        e = self.feature_errors(Xw)
        s = e.max(axis=1)
        return pd.DataFrame({
            "start": df.loc[starts, "Time."].to_numpy(),
            "end": df.loc[starts + WIN - 1, "Time."].to_numpy(),
            "score": s / self.score_thr,                # > 1 là bất thường
            "anomaly": s > self.score_thr,
            "top_feature": [self.features[i] for i in e.argmax(axis=1)],
        })

    def save(self, folder) -> None:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        self.model.save(folder / "model.keras")
        meta = {"features": self.features, "mean": self.mean.tolist(), "std": self.std.tolist(),
                "thr_f": self.thr_f.tolist(), "score_thr": self.score_thr, "win": WIN}
        (folder / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, folder) -> "Detector":
        import keras
        folder = Path(folder)
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        if meta["win"] != WIN:
            raise ValueError(f"Model train với WIN={meta['win']}, code đang WIN={WIN}")
        return cls(keras.models.load_model(folder / "model.keras"), meta["features"],
                   np.array(meta["mean"]), np.array(meta["std"]), np.array(meta["thr_f"]), meta["score_thr"])


def train(df: pd.DataFrame, epochs: int = 30, val_frac: float = 0.2, verbose: int = 1) -> Detector:
    """Mỗi ngày: (1 - val_frac) đầu để train, phần cuối để val/hiệu chỉnh ngưỡng."""
    import keras
    feat = make_features(df)
    bad, seg = _segments(df, feat)
    pos = df.groupby("day").cumcount() / df.groupby("day")["day"].transform("size")
    is_tr = pos < 1 - val_frac

    ok = is_tr & ~bad
    features = [c for c in feat if feat.loc[ok, c].std() > 1e-6]
    mean = feat.loc[ok, features].mean().to_numpy()
    std = feat.loc[ok, features].std().clip(lower=STD_FLOOR).to_numpy()
    det = Detector(None, features, mean, std, np.ones(len(features)), 1.0)

    X = det.transform(feat.fillna(0))
    Xtr, _ = _windows(X, df, bad, seg, is_tr, STEP)
    Xva, _ = _windows(X, df, bad, seg, ~is_tr, STEP)
    if verbose:
        print(f"{len(features)} đặc trưng · train {len(Xtr)} cửa sổ · val {len(Xva)} cửa sổ")

    det.model = build_model(len(features))
    det.model.fit(Xtr, Xtr, validation_data=(Xva, Xva), epochs=epochs, batch_size=128, verbose=verbose,
                  callbacks=[keras.callbacks.EarlyStopping(patience=4, restore_best_weights=True)])

    det.thr_f = np.percentile(det.feature_errors(Xva), 99.5, axis=0).clip(min=1e-3)
    det.score_thr = float(np.percentile(det.feature_errors(Xva).max(axis=1), 99.5))
    return det
