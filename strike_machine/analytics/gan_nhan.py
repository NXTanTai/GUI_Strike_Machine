# -*- coding: utf-8 -*-
"""Gan nhan ban tu dong cho du lieu may danh kich (file ml_YYYYMMDD.csv, 1 giay/dong).

  python gan_nhan.py quet  <thu_muc_ml> [thu_muc_ket_qua]   -> ung_vien.csv, su_kien.csv, tom_tat_ngay.csv, hinh/*.png
  (mo ung_vien.csv, dien cot ket_luan / fault / loc / sev)
  python gan_nhan.py xuat  <thu_muc_ket_qua>                -> labels_that.csv (loi that, dung de kiem tra mo hinh)

Chi doc file du lieu, khong ghi gi xuong PLC. Can: pandas, numpy, matplotlib.
"""
import sys, glob, os, re
import numpy as np, pandas as pd

# ---------- Nguong: chinh o day ----------
CFG = dict(
    I_BAT=12.0,        # A: heater khi dang chay day dong
    I_TAT=2.0,         # A: coi nhu khong co dong
    GIAY_DINH=12,      # s: lenh tat ma dong van day >= bao lau
    GIAY_HO=12,        # s: lenh bat ma khong co dong >= bao lau
    LOI_VUOT=300, GIAY_LOI=5,    # nhiet loi cao hon nguong cat >300 C trong >=5 s (vuot it hon la binh thuong o may nay)
    T1T2=6, PHUT_T1T2=5, # Temp1 thap hon Temp2 >6 C trong >=5 phut, khong tinh 30 phut sau khi doi SV nhiet do
    NHAY=12,           # C: Temp1/2/3 nhay giua 2 giay lien tiep
    Z=6, PHUT_Z=20,    # lech khoi muc binh thuong > 6 lan do phan tan, >=20 phut
    PHUT_ON_DINH=60,   # bo qua 60 phut sau khi doi cai dat / bat may
    PHUT_NEN=120,      # moi cai dat can >=120 phut o CAC NGAY KHAC de co muc binh thuong
    GOP_PHUT=10,       # gop cac doan cung loai cach nhau < 10 phut
    TU_NGAY="2026-11-30 17:13",  # cau hinh may hien tai, dung de tinh muc binh thuong
)
# do phan tan toi thieu, de lech rat nho khong thanh bao dong
SAN = dict(dT1=1.0, T2=1.5, T3=1.5, loi=15.0, ap=0.03, itv=0.05, duty=0.05)
TEN = dict(dT1="Temp1 − SV", T2="Temp2 − SV", T3="Temp3 − SV", loi="nhiệt lõi − SV", ap="áp ống (đỉnh)", itv="ITV (đỉnh)", duty="tỉ lệ bật heater")
PHA = {1: "A", 2: "B"}
SET = ["TemperatureSetting", "PressureSetting", "TempLimitHeater", "Air_FillingTime", "Air_ReleaseTime"]

def cot():
    c = ["Time.", "PLC Connection", "Serial Connection AIR_HEATER", "Bit_Alarm", "T0_TemperatureSetting"]
    for s in (1, 2):
        c += [f"P{s}_{x}" for x in SET + ["Current_Temp1", "Current_Temp2", "Current_Temp3", "Current_TempHeater", "Current_PressureHose",
              "Current_PressureITV", "Temp1Offset", "Temp2Offset", "Temp3Offset", "Number_Test_Times", "Start_Heat", "Start_Pressure"]]
        c += [f"Out_Heat{s}", f"I_{PHA[s]}_AIR_HEATER"]
    return c

def doc(f):
    co = pd.read_csv(f, nrows=0).columns
    d = pd.read_csv(f, usecols=[c for c in cot() if c in co], low_memory=False)
    d["t"] = pd.to_datetime(d.pop("Time."), errors="coerce")
    for c in d.columns.drop("t"):
        d[c] = pd.to_numeric(d[c].replace({"True": 1, "False": 0, True: 1, False: 0}), errors="coerce")   # o trong giu NaN
    d = d.dropna(subset=["t"]).sort_values("t").drop_duplicates("t").reset_index(drop=True)
    # O cai dat bi trong ~1% so giay do mat mot lan doc: cai dat khong tu bien mat nen lay gia tri truoc do (toi da 60 dong).
    # So do cua cam bien thi KHONG dien.
    cd = [c for c in d if any(k in c for k in ("Setting", "TempLimitHeater", "FillingTime", "ReleaseTime", "Offset", "Start_"))]
    d[cd] = d[cd].ffill(limit=60)
    return d

def doan(mask, t, giay):
    """Cac doan mask=True lien tuc, dai >= giay. Mat du lieu > 3 s thi cat doan."""
    m = mask.fillna(False).to_numpy(bool); g = t.diff().dt.total_seconds().fillna(0).to_numpy() > 3
    k = np.cumsum(np.r_[True, m[1:] != m[:-1]] | g)
    x = pd.DataFrame(dict(k=k, t=t.to_numpy(), i=np.arange(len(m))))[m].groupby("k").agg(a=("t", "first"), b=("t", "last"), i=("i", "first"), j=("i", "last"))
    return x[(x.b - x.a).dt.total_seconds() >= giay - 1]

def gop(r):
    out = []
    for x in sorted(r, key=lambda x: (x["loai"], x["tram"], x["bat_dau"])):
        p = out[-1] if out else None
        if p and (p["loai"], p["tram"]) == (x["loai"], x["tram"]) and x["bat_dau"] - p["ket_thuc"] < pd.Timedelta(minutes=CFG["GOP_PHUT"]):
            p["ket_thuc"] = max(p["ket_thuc"], x["ket_thuc"]); p["so_doan"] += 1
            if x["do_lon"] > p["do_lon"]: p["do_lon"], p["bang_chung"] = x["do_lon"], x["bang_chung"]
        else: out.append(dict(x, so_doan=1))
    return out

def luat(d):
    r, t = [], d.t
    ok = d.get("Serial Connection AIR_HEATER", pd.Series(1, index=d.index)).fillna(0) > 0
    for s in (1, 2):
        I, O, H = d[f"I_{PHA[s]}_AIR_HEATER"], d[f"Out_Heat{s}"], d[f"P{s}_Current_TempHeater"]
        L = d[f"P{s}_TempLimitHeater"]; H = H.where(H.between(0, 1300))
        def them(x, loai, uu, txt, lon):
            r.append(dict(bat_dau=x.a, ket_thuc=x.b, tram=f"P{s}", loai=loai, uu_tien=uu, bang_chung=txt, do_lon=lon))
        for x in doan((O == 0) & (I > CFG["I_BAT"]) & ok, t, CFG["GIAY_DINH"]).itertuples():
            n = (x.b - x.a).total_seconds() + 1; them(x, "Dính contactor", 1, f"lệnh tắt, dòng {I[x.i:x.j+1].median():.1f} A kéo dài {n:.0f} s", n)
        for x in doan((O == 1) & (I < CFG["I_TAT"]) & ok, t, CFG["GIAY_HO"]).itertuples():
            n = (x.b - x.a).total_seconds() + 1; them(x, "Có lệnh nhưng không có dòng", 1, f"lệnh bật {n:.0f} s, dòng cao nhất {I[x.i:x.j+1].max():.1f} A", n)
        for x in doan(H > L + CFG["LOI_VUOT"], t, CFG["GIAY_LOI"]).itertuples():
            v = H[x.i:x.j+1].max(); them(x, "Nhiệt lõi quá cao", 1, f"đỉnh {v:.0f} °C, ngưỡng cắt {L[x.i]:.0f} °C", v - L[x.i])
        # Cam bien Temp1 doc thap: Temp1 kem Temp2 bat thuong luc dang nong (so voi nhau nen thay duoc ngay ca khi chua on dinh)
        T1, T2 = [d[f"P{s}_Current_Temp{k}"] - d[f"P{s}_Temp{k}Offset"].fillna(0) for k in (1, 2)]; h = (T1 - T2).rolling(60, min_periods=30).median()
        sv = d[f"P{s}_TemperatureSetting"]; moi = (sv.ffill().diff().fillna(0) != 0).astype(int).rolling(1800, min_periods=1).max() > 0
        nong = (d[f"P{s}_Start_Heat"] == 1) & (d[f"P{s}_Start_Pressure"] == 1) & (T2 > 80) & ~moi
        for x in doan((h < -CFG["T1T2"]) & nong, t, 60 * CFG["PHUT_T1T2"]).itertuples():
            v = h[x.i:x.j+1].median(); them(x, "Temp1 đọc thấp hơn Temp2", 1, f"Temp1 − Temp2 = {v:.1f} °C (bình thường khoảng −3 đến +4)", -v)
        # Cam bien tut ve am / ma loi (dung 0.0 thuong la PLC chua gui so, nen khong tinh)
        for k in ("Temp1", "Temp2", "Temp3", "TempHeater"):
            T = d[f"P{s}_Current_{k}"]
            for x in doan((T < -1) | (T > 1300), t, 1).itertuples():
                v = T[x.i:x.j+1].min(); n = (x.b - x.a).total_seconds() + 1; j = min(x.j + 300, len(T) - 1)
                them(x, f"{k} mất tín hiệu", 1, f"thấp nhất {v:.1f} °C trong {n:.0f} s; 5 phút sau đọc {T[j]:.1f} °C", abs(v))
        for k in (1, 2, 3):
            T = d[f"P{s}_Current_Temp{k}"]; dt = t.diff().dt.total_seconds(); j = T.diff().abs()
            for i in np.flatnonzero((j > CFG["NHAY"]) & (dt < 3) & (T > 0) & (T.shift() > 0)):
                them(type("x", (), dict(a=t[i-1], b=t[i])), f"Temp{k} nhảy số", 2, f"{T[i-1]:.1f} → {T[i]:.1f} °C trong {dt[i]:.1f} s", j[i])
    return gop(r)

def su_kien(d):
    """Thay doi do nguoi van hanh / ket noi: khong phai loi, dung lam moc va de loai doan qua do."""
    e = []
    for s in (0, 1, 2):
        for c in (["T0_TemperatureSetting"] if s == 0 else [f"P{s}_{x}" for x in SET + ["Temp1Offset", "Temp2Offset", "Temp3Offset"]]):
            if c not in d: continue
            v = d[c].dropna(); q = v[(v != v.shift()) & v.shift().notna()]
            e += [dict(luc=d.t[i], tram=f"P{s}" if s else "T0", su_kien=f"đổi {c}: {v.shift()[i]:g} → {q[i]:g}") for i in q.index]
        if s:
            v = d[f"P{s}_Number_Test_Times"].dropna(); q = v[(v < v.shift() - 50)]
            e += [dict(luc=d.t[i], tram=f"P{s}", su_kien="reset bộ đếm (ống mới)") for i in q.index]
    g = d.t.diff().dt.total_seconds()
    e += [dict(luc=d.t[i], tram="", su_kien=f"mất dữ liệu {g[i]:.0f} s") for i in np.flatnonzero(g > 60)]
    return e

def phut(d):
    """Dac trung 1 phut cho tung tram, chi lay luc chay on dinh."""
    R = []
    for s in (1, 2):
        g = lambda x: d[f"P{s}_{x}"]
        sv = g("TemperatureSetting") - g("Temp1Offset").fillna(0)                     # nhiet do that duoc giu (SV - offset)
        x = pd.DataFrame(dict(t=d.t.dt.floor("min"), dT1=g("Current_Temp1") - g("TemperatureSetting"), T2=g("Current_Temp2") - g("Temp2Offset").fillna(0) - sv,
            T3=g("Current_Temp3") - g("Temp3Offset").fillna(0) - sv, loi=g("Current_TempHeater").where(lambda v: v.between(0, 1300)) - sv, duty=d[f"Out_Heat{s}"],
            ap=g("Current_PressureHose"), itv=g("Current_PressureITV"), chay=((g("Start_Heat") == 1) & (g("Start_Pressure") == 1)).astype(float)))
        x["cd"] = g("TemperatureSetting").map("{:g}".format) + "|" + g("PressureSetting").map("{:g}".format) + "|" + g("TempLimitHeater").map("{:g}".format) + "|" + \
                  g("Air_FillingTime").map("{:g}".format) + "/" + g("Air_ReleaseTime").map("{:g}".format) + "|T0 " + d["T0_TemperatureSetting"].map("{:g}".format)
        a = x.groupby("t").agg(**{k: (k, "mean") for k in ("dT1", "T2", "T3", "loi", "duty", "chay")}, ap=("ap", "max"), itv=("itv", "max"),
                               cd=("cd", "last"), n=("cd", "size"), k=("cd", "nunique"))
        a["tram"] = f"P{s}"; a["on"] = (a.chay > .95) & (a.n > 40) & (a.k == 1)
        same = a.cd.eq(a.cd.shift()) & a.on & a.on.shift(fill_value=False) & (a.index.to_series().diff() <= pd.Timedelta(minutes=3))
        a["tuoi"] = same.groupby((~same).cumsum()).cumsum()
        # dac trung cham: trung binh truot 10 phut de bo dao dong cua nhiet loi
        dinh = a[["ap", "itv"]].rolling(10, min_periods=6).max()                    # dinh ap: lay max 10 phut, vi file 1 s hay bo lo dinh
        a[list(SAN)] = a[list(SAN)].rolling(10, min_periods=6).mean(); a[["ap", "itv"]] = dinh
        R.append(a.reset_index())
    a = pd.concat(R, ignore_index=True); a["dung"] = a.on & (a.tuoi >= CFG["PHUT_ON_DINH"]) & ~a.cd.str.contains("nan")
    return a

def lech(A):
    """Ung vien thong ke: so moi phut voi trung vi/MAD cua cung tram + cung cai dat o CAC NGAY KHAC."""
    A["ngay"] = A.t.dt.date; r = []; A["nen"] = False
    base = A[A.dung & (A.t >= CFG["TU_NGAY"])]
    for (tr, cd, ng), x in A[A.dung & (A.t >= CFG["TU_NGAY"])].groupby(["tram", "cd", "ngay"]):
        b = base[(base.tram == tr) & (base.cd == cd) & (base.ngay != ng)]
        if len(b) < CFG["PHUT_NEN"]: continue
        A.loc[x.index, "nen"] = True
        for k in SAN:
            med = b[k].median(); mad = max(1.4826 * (b[k] - med).abs().median(), SAN[k]); z = (x[k] - med) / mad
            hit = z.abs() > CFG["Z"]; kid = ((hit != hit.shift()) | (x.t.diff() > pd.Timedelta(minutes=3))).cumsum()
            for _, y in x[hit].groupby(kid[hit]):
                if len(y) < CFG["PHUT_Z"]: continue
                r.append(dict(bat_dau=y.t.iloc[0], ket_thuc=y.t.iloc[-1] + pd.Timedelta(seconds=59), tram=tr, loai=f"Lệch {TEN[k]}", uu_tien=3,
                    bang_chung=f"{y[k].median():.2f}, bình thường {med:.2f} (cài đặt {cd})", do_lon=float(z[y.index].abs().max())))
    # cung tram, trung gio -> mot ung vien, vi thuong cung mot nguyen nhan
    out = []
    for x in sorted(gop(r), key=lambda x: (x["tram"], x["bat_dau"])):
        p = out[-1] if out else None
        if p and p["tram"] == x["tram"] and x["bat_dau"] <= p["ket_thuc"] + pd.Timedelta(minutes=30):
            p["ket_thuc"] = max(p["ket_thuc"], x["ket_thuc"]); p["so_doan"] += x["so_doan"]; p["do_lon"] = max(p["do_lon"], x["do_lon"])
            if x["loai"] not in p["loai"]: p["loai"] += " + " + x["loai"].replace("Lệch ", ""); p["bang_chung"] += "; " + x["bang_chung"]
        else: out.append(dict(x))
    return out

def ve(d, u, f):
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    s = int(u["tram"][1]); dai = u["ket_thuc"] - u["bat_dau"]; le = max(pd.Timedelta(minutes=3), min(dai, pd.Timedelta(hours=1)))
    x = d[(d.t >= u["bat_dau"] - le) & (d.t <= u["ket_thuc"] + le)]
    if len(x) > 6000: x = x.iloc[::len(x)//6000 + 1]
    fig, ax = plt.subplots(4, 1, figsize=(11, 8), sharex=True, constrained_layout=True)
    for k, c in zip((1, 2, 3), ("#2a78d6", "#1baf7a", "#eda100")): ax[0].plot(x.t, x[f"P{s}_Current_Temp{k}"], lw=1, color=c, label=f"Temp{k}")
    ax[0].plot(x.t, x[f"P{s}_TemperatureSetting"], lw=1, color="#777", ls="--", label="SV")
    H = x[f"P{s}_Current_TempHeater"]; ax[1].plot(x.t, H.where(H.between(0, 1300)), lw=1, color="#2a78d6", label="Nhiệt lõi"); ax[1].plot(x.t, x[f"P{s}_TempLimitHeater"], color="#777", ls="--", lw=1, label="Ngưỡng cắt")
    ax[2].plot(x.t, x[f"I_{PHA[s]}_AIR_HEATER"], lw=1, color="#2a78d6", label="Dòng heater (A)"); ax[2].fill_between(x.t, 0, x[f"Out_Heat{s}"].fillna(0) * 5, step="post", color="#eda100", alpha=.5, lw=0, label="Lệnh bật")
    ax[3].plot(x.t, x[f"P{s}_Current_PressureHose"], lw=.8, color="#2a78d6", label="Áp ống"); ax[3].plot(x.t, x[f"P{s}_Current_PressureITV"], lw=.8, color="#1baf7a", label="ITV")
    for a, y in zip(ax, ("°C", "°C", "A", "bar")):
        a.axvspan(u["bat_dau"], u["ket_thuc"], color="#e34948", alpha=.12, lw=0); a.set_ylabel(y); a.legend(loc="upper left", bbox_to_anchor=(1, 1), fontsize=8, frameon=False)
        a.grid(alpha=.25); a.spines[["top", "right"]].set_visible(False)
    fig.suptitle(f"#{u['id']}  {u['tram']}  {u['loai']}\n{u['bang_chung'][:150]}", fontsize=10, ha="left", x=.01); fig.savefig(f, dpi=80); plt.close(fig)

def quet(vao, ra):
    os.makedirs(f"{ra}/hinh", exist_ok=True)
    fs = sorted(f for f in glob.glob(f"{vao}/**/ml_*.csv", recursive=True) if re.fullmatch(r"ml_\d{8}\.csv", os.path.basename(f)))
    if not fs: sys.exit("Khong thay file ml_YYYYMMDD.csv")
    if os.path.exists(f"{ra}/ung_vien.csv"): sys.exit(f"{ra}/ung_vien.csv da co (co the ban da dien nhan). Hay chon thu muc ket qua khac.")
    U, E, A, S = [], [], [], []
    for f in fs:
        d = doc(f); u = luat(d); e = su_kien(d); a = phut(d); U += u; E += e; A.append(a)
        S.append(dict(ngay=re.search(r"\d{8}", f)[0], so_dong=len(d), phut_on_dinh_P1=int((a.dung & (a.tram == "P1")).sum()), phut_on_dinh_P2=int((a.dung & (a.tram == "P2")).sum()), su_kien_van_hanh=len(e)))
        print(os.path.basename(f), len(d), "dong")
    A = pd.concat(A, ignore_index=True); U += lech(A); U = sorted(U, key=lambda x: (x["uu_tien"], x["bat_dau"]))
    for i, u in enumerate(U, 1): u["id"] = i
    if not U:
        pd.DataFrame(E).to_csv(f"{ra}/su_kien.csv", index=False, encoding="utf-8-sig")
        print("Khong co doan nao dang ngo trong cac file nay."); return None, None
    C = pd.DataFrame(U); C["phut"] = ((C.ket_thuc - C.bat_dau).dt.total_seconds() / 60).round(1); ng = C.bat_dau.dt.strftime("%Y%m%d")
    S = pd.DataFrame(S).set_index("ngay"); S["can_xem"] = ng.value_counts().reindex(S.index).fillna(0).astype(int)
    for p in (1, 2, 3): S[f"uu_tien_{p}"] = ng[C.uu_tien == p].value_counts().reindex(S.index).fillna(0).astype(int)
    S["phut_chua_co_muc_nen"] = A[A.dung & ~A.nen].groupby(A.t.dt.strftime("%Y%m%d")).size().reindex(S.index).fillna(0).astype(int)
    for f in fs:
        k = re.search(r"\d{8}", f)[0]; V = [u for u in U if u["bat_dau"].strftime("%Y%m%d") == k]
        if V:
            d = doc(f)
            for u in V: ve(d, u, f"{ra}/hinh/{u['id']:03d}.png")
    C["hinh"] = C.id.map("hinh/{:03d}.png".format)
    for c in ("ket_luan", "fault", "loc", "sev", "ghi_chu"): C[c] = ""
    C = C[["id", "uu_tien", "bat_dau", "ket_thuc", "phut", "tram", "loai", "bang_chung", "so_doan", "hinh", "ket_luan", "fault", "loc", "sev", "ghi_chu"]]
    for c in ("bat_dau", "ket_thuc"): C[c] = C[c].dt.strftime("%Y-%m-%d %H:%M:%S")
    C.to_csv(f"{ra}/ung_vien.csv", index=False, encoding="utf-8-sig"); pd.DataFrame(E).to_csv(f"{ra}/su_kien.csv", index=False, encoding="utf-8-sig"); S.to_csv(f"{ra}/tom_tat_ngay.csv", encoding="utf-8-sig")
    print(S.to_string()); return C, S

def xuat(ra):
    C = pd.read_csv(f"{ra}/ung_vien.csv", dtype=str, encoding="utf-8-sig").fillna(""); k = C.ket_luan.str.strip().str.lower()
    la = k.replace({"dung": "đúng", "gia": "giả", "chua ro": "chưa rõ", "chưa ro": "chưa rõ", "trung": "trùng"}); sai = ~la.isin(["", "đúng", "giả", "chưa rõ", "trùng"])
    if sai.any(): sys.exit(f"ket_luan khong hop le o id: {list(C.id[sai])} (chi dung: đúng / giả / chưa rõ / trùng)")
    Y = C[la == "đúng"]; thieu = Y[(Y.fault == "") | (Y["loc"] == "") | (Y.sev == "")]
    if len(thieu): sys.exit(f"Dong 'đúng' con thieu fault/loc/sev, id: {list(thieu.id)}")
    pd.DataFrame(dict(inject_id="REAL_" + Y.id.str.zfill(3), start=Y.bat_dau, end=Y.ket_thuc, fault=Y.fault, loc=Y["loc"], sev=Y.sev)).to_csv(f"{ra}/labels_that.csv", index=False)
    # Moi doan khong phai "giả" deu bo khoi tap BINH THUONG. Loi that bo them 45 phut sau do, vi may con dang on dinh lai.
    B = C[la != "giả"][["id", "bat_dau", "ket_thuc", "tram"]].copy(); m = la[la != "giả"].isin(["đúng", "trùng"])
    e = pd.to_datetime(B.ket_thuc); B["ket_thuc"] = e.where(~m, e + pd.Timedelta(minutes=45)).dt.strftime("%Y-%m-%d %H:%M:%S")
    B.to_csv(f"{ra}/loai_khoi_train.csv", index=False, encoding="utf-8-sig")
    print(f"labels_that.csv: {len(Y)} loi that | gia: {(la == 'giả').sum()} | chua xem/chua ro: {la.isin(['', 'chưa rõ']).sum()} doan -> loai_khoi_train.csv")

if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] not in ("quet", "xuat"): sys.exit(__doc__)
    quet(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "nhan") if sys.argv[1] == "quet" else xuat(sys.argv[2])
