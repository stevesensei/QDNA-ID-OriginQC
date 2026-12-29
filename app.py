# app.py
"""
Project Title: QDNA-ID: Quantum Device Native Authentication
Developed by: Osamah N. Neamah


Streamlit dashboard (hardware-first):
- List available OriginQ real devices
- Run a session on real hardware (auto-pick or selected)
- Time-series analytics for features per device (not raw file dumps)
- One-click verification (per session or bulk for a backend)
- Cross-device comparison & device fingerprinting + session identification
"""

import os
import json
import datetime as dt
from pathlib import Path
from typing import List, Dict, Any, Tuple

import streamlit as st
import pandas as pd
import numpy as np

import devices
from config import Schedule, collector
from challenge import import_results, read_checkpoint, run_session_on_hardware
from verification import verify as verify_triple
from crypto import load_hmac_key

# -------------------- Constants --------------------
ROOT = "qdna_sessions"
os.makedirs(ROOT, exist_ok=True)

FEATURE_KEYS_ORDERED = [
    "chsh_S",
    "avg_entropy",
    "std_entropy",
    "avg_variance",
    "avg_imbalance",
    "drift_sum",
]
DEFAULT_METRICS = ["chsh_S", "avg_entropy", "drift_sum"]

FINGERPRINT_AGG = "median"  # "median" or "mean"
MIN_SESSIONS_FOR_FINGERPRINT = 3

DISPLAY_LABELS = {
    "chsh_S": "CHSH S 值", "avg_entropy": "平均熵", "std_entropy": "熵的标准差",
    "avg_variance": "平均概率方差", "avg_imbalance": "平均不平衡度", "drift_sum": "漂移指标",
    "timestamp": "时间（UTC）", "qdna_id": "会话编号", "backend": "设备",
    "sessions": "会话数", "metric": "指标", "fingerprint_ready": "指纹样本是否充足",
    "cosine_sim": "余弦相似度", "euclidean": "欧氏距离", "ok": "验证结果",
    "hmac": "HMAC 验证", "rsa": "RSA 验证", "provenance": "来源信息",
    "checks": "检查项", "details": "详细信息", "reason": "原因", "paths": "文件路径",
    "hmac_match": "HMAC 是否匹配", "rsa_valid": "RSA 签名是否有效",
    "provenance_present": "是否包含来源信息", "raw_hash_match": "原始数据哈希是否匹配",
    "identities_match": "会话与设备信息是否一致", "features_recomputed": "特征重算是否一致",
    "rsa_required": "必需的 RSA 验证是否通过", "used_public_key_source": "验证公钥来源",
    "sign_file": "签名文件", "project_name": "项目名称", "token_provided": "是否已配置密钥",
    "channel_used": "连接通道", "service_ok": "服务是否连接成功", "service_error": "连接错误",
    "devices_count_real": "真机数量", "device_names_real": "真机名称",
    "project_title": "项目名称", "developer": "原作者", "project_namespace": "项目命名空间",
    "connection": "认证环境变量", "channel": "连接通道", "provider": "平台",
    "spec_version": "记录格式版本", "created_at_utc": "创建时间（UTC）",
    "provenance_id": "来源记录编号", "runtime": "运行环境版本", "execution": "执行信息",
    "chip_snapshot": "芯片标定快照", "experiment": "实验方案", "attestation_scope": "验证范围",
    "job_id": "任务编号", "job_ids": "任务编号列表", "tasks": "线路任务",
    "job_status": "任务状态", "submission_mode": "提交方式", "circuit_index": "线路索引",
    "batch_size": "批量线路数", "batch_metadata": "批量任务元数据", "result_index": "结果索引",
    "physical_qubits_requested": "请求的物理比特", "options": "执行选项", "bit_order": "位序",
    "counts_source": "计数来源", "mapping_qprog": "映射后的线路", "mapping_qubit": "比特映射",
    "subtask_id": "子任务编号", "export_sha256": "补传文件 SHA-256", "result_origin": "结果来源",
    "src_qubits": "源比特", "target_cbits": "目标经典比特", "measure_qubits": "测量比特",
    "missing_metadata": "未返回的元数据", "chip_id": "芯片编号", "num_qubits": "比特数",
    "available_qubits": "可用比特", "topology": "连接拓扑", "basic_gates": "原生门集",
    "single_qubit_calibration": "单比特标定", "two_qubit_calibration": "双比特标定",
    "qubit": "比特", "qubits": "比特对", "gate_fidelity": "门保真度",
    "readout_fidelity": "读出保真度", "fidelity": "保真度", "t1": "T1", "t2": "T2",
    "specified_block": "指定物理比特块", "amend_flag": "误差缓解模式", "mapping": "映射",
    "optimization": "优化", "use_cz_pattern": "串扰抑制", "is_prob_counts": "概率输出",
}
DISPLAY_VALUES = {
    "no_hmac_or_signature": "缺少 HMAC 签名或验证密钥（历史记录可能未启用）", "no_rsa_or_signature": "缺少 RSA 签名",
    "no_public_key": "缺少公钥", "embedded_pem": "内嵌公钥", "env_path": "环境变量指定的公钥",
    "sign_json_path": "签名记录指定的公钥", "files_missing": "缺少会话文件",
    "FINISHED": "已完成", "per_circuit": "逐线路提交", "batch": "原生批量提交", "raw_integer_counts": "原始整数计数",
    "manual_export": "手动补传", "manual_probability_counts": "由导出概率与采样次数还原",
    "manual_integer_counts": "导出文件中的整数计数", "mixed_cloud_and_manual": "云端计数与补传结果",
    "manual_mixed": "补传计数和概率还原结果",
    "public_poc_12_circuits": "公开 PoC 的 12 条线路", "originq": "本源量子",
    "originq_qcloud": "本源量子云", "unavailable": "不可用",
    "CHSH correlation witness; not remote hardware certification": "CHSH 相关性见证，不构成远程硬件真实性认证",
}


def _label(key):
    if key in DISPLAY_LABELS:
        return DISPLAY_LABELS[key]
    if isinstance(key, str) and key.startswith("fp_"):
        return _label(key[3:]) + "（指纹）"
    if isinstance(key, str) and key.endswith("_fp"):
        return key[:-3] + " 指纹"
    return key


def _display_frame(frame):
    shown = frame.copy()
    for column in shown.columns:
        if column in ("ok", "hmac", "rsa", "provenance", "fingerprint_ready"):
            shown[column] = [
                ("充足" if value else "不足") if column == "fingerprint_ready"
                else "通过" if value is True else "未通过" if value is False
                else DISPLAY_VALUES.get(value, value)
                for value in shown[column].tolist()
            ]
    shown.columns = [_label(column) for column in shown.columns]
    if shown.index.name:
        shown.index.name = _label(shown.index.name)
    return shown


def _display_json(value):
    if isinstance(value, dict):
        return {_label(key): _display_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_display_json(item) for item in value]
    if isinstance(value, str):
        return DISPLAY_VALUES.get(value, value)
    if isinstance(value, bool):
        return "是" if value else "否"
    return value

# -------------------- Helpers --------------------
def _backend_dirs() -> List[str]:
    return sorted([d for d in os.listdir(ROOT) if os.path.isdir(os.path.join(ROOT, d))])

def _paths_for_id(backend: str, qdna_id: str) -> Dict[str, str]:
    base = os.path.join(ROOT, backend)
    return {
        "raw": os.path.join(base, f"{qdna_id}_raw.json"),
        "features": os.path.join(base, f"{qdna_id}_features.json"),
        "sign": os.path.join(base, f"{qdna_id}_sign.json"),
    }

def _parse_timestamp_from_qdna(qdna_id: str) -> dt.datetime:
    ts = qdna_id.replace("QDNAID", "").split("_")[0]
    return dt.datetime.strptime(ts, "%Y%m%d%H%M%S")

def _load_features_df(backend: str) -> pd.DataFrame:
    base = os.path.join(ROOT, backend)
    if not os.path.isdir(base):
        return pd.DataFrame(columns=["timestamp", "qdna_id", "backend"] + FEATURE_KEYS_ORDERED)

    feat_files = sorted([f for f in os.listdir(base) if f.endswith("_features.json")])
    rows = []
    for ff in feat_files:
        qdna_id = ff.replace("_features.json", "")
        paths = _paths_for_id(backend, qdna_id)
        try:
            with open(paths["features"], "r") as f:
                obj = json.load(f)
            features = (obj or {}).get("features", {})
            if os.path.exists(paths["raw"]):
                with open(paths["raw"], "r") as rf:
                    raw = json.load(rf)
                ts_str = raw.get("timestamp_utc")
                ts = pd.to_datetime(ts_str, format="%Y%m%d%H%M%S") if ts_str else _parse_timestamp_from_qdna(qdna_id)
            else:
                ts = _parse_timestamp_from_qdna(qdna_id)
            rows.append({
                "timestamp": pd.to_datetime(ts),
                "qdna_id": qdna_id,
                "backend": backend,
                **{k: features.get(k, None) for k in FEATURE_KEYS_ORDERED},
            })
        except Exception:
            continue

    if not rows:
        return pd.DataFrame(columns=["timestamp", "qdna_id", "backend"] + FEATURE_KEYS_ORDERED)

    df = pd.DataFrame(rows).sort_values("timestamp").reset_index(drop=True)
    return df

def _load_all_features() -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    for b in _backend_dirs():
        df = _load_features_df(b)
        if not df.empty:
            out[b] = df
    return out

def _verify_one(backend: str, qdna_id: str) -> Dict[str, Any]:
    return verify_triple(ROOT, backend, qdna_id)

def _verify_all(backend: str) -> pd.DataFrame:
    base = os.path.join(ROOT, backend)
    if not os.path.isdir(base):
        return pd.DataFrame(columns=["qdna_id", "ok", "hmac", "rsa", "provenance"])

    raw_files = sorted([f for f in os.listdir(base) if f.endswith("_raw.json")])
    ids = [f.replace("_raw.json", "") for f in raw_files]
    rows = []
    for qdna_id in ids:
        v = _verify_one(backend, qdna_id)
        checks = v.get("checks", {})
        rows.append({
            "qdna_id": qdna_id,
            "ok": v.get("ok"),
            "hmac": checks.get("hmac_match"),
            "rsa": checks.get("rsa_valid"),
            "provenance": checks.get("provenance_present"),
        })
    return pd.DataFrame(rows).sort_values(["ok", "qdna_id"], ascending=[True, True])

# -------------------- Fingerprinting & Similarity --------------------
def _robust_fingerprint(df: pd.DataFrame, keys: List[str], agg: str = FINGERPRINT_AGG) -> Tuple[np.ndarray, Dict[str, float]]:
    if df.empty:
        return np.full(len(keys), np.nan, float), {k: np.nan for k in keys}
    if agg == "median":
        fp_vals = np.nanmedian(df[keys].to_numpy(dtype=float), axis=0)
    else:
        fp_vals = np.nanmean(df[keys].to_numpy(dtype=float), axis=0)
    mapping = {k: float(fp_vals[i]) if not np.isnan(fp_vals[i]) else np.nan for i, k in enumerate(keys)}
    return fp_vals.astype(float), mapping

def _cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    a = np.array(a, dtype=float); b = np.array(b, dtype=float)
    mask = ~(np.isnan(a) | np.isnan(b))
    if mask.sum() == 0: return np.nan
    a_m = a[mask]; b_m = b[mask]
    denom = (np.linalg.norm(a_m) * np.linalg.norm(b_m))
    if denom == 0: return np.nan
    return float(np.dot(a_m, b_m) / denom)

def _euclidean_distance(a: np.ndarray, b: np.ndarray) -> float:
    a = np.array(a, dtype=float); b = np.array(b, dtype=float)
    mask = ~(np.isnan(a) | np.isnan(b))
    if mask.sum() == 0: return np.nan
    return float(np.linalg.norm(a[mask] - b[mask]))

def _identify_session_device(target_vec: np.ndarray, device_fps: Dict[str, np.ndarray]) -> pd.DataFrame:
    rows = []
    for backend, fp in device_fps.items():
        rows.append({
            "backend": backend,
            "cosine_sim": _cosine_similarity(target_vec, fp),
            "euclidean": _euclidean_distance(target_vec, fp)
        })
    df = pd.DataFrame(rows)
    df["cos_rank"] = df["cosine_sim"].rank(ascending=False, method="dense")
    df["euc_rank"] = df["euclidean"].rank(ascending=True, method="dense")
    df = df.sort_values(["cos_rank", "euc_rank", "backend"]).reset_index(drop=True)
    return df[["backend", "cosine_sim", "euclidean"]]

def _start_collection():
    values = st.session_state
    try:
        minutes = values.schedule_interval * (60 if values.schedule_unit == "小时" else 1)
        plan = Schedule(tuple(values.schedule_devices), minutes, values.schedule_seed.strip(),
                        values.schedule_shots, values.schedule_mode)
        collector.start(plan, immediate=values.schedule_now)
    except Exception as exc:
        values.schedule_error = devices.safe_error(exc)


@st.fragment(run_every=5)
def _schedule_panel(device_names, connected):
    status = collector.status()
    plan = status["plan"]
    st.subheader("定时采集")
    st.caption("同一仪表盘进程共享一个计划。关闭网页后仍会采集，退出仪表盘进程后计划结束。")
    error = st.session_state.pop("schedule_error", None)
    if error:
        st.error(error)
    if status["running"] or status["active"]:
        current = status["current"]
        if not status["running"]:
            st.warning("正在收尾，已停止后续提交。当前任务结束后可重新启动。")
        elif current:
            st.info(f"正在采集 {current}")
        elif status["active"]:
            st.info("等待下一台设备")
        else:
            st.success("计划运行中，等待下次采集")
        if status["next_run"]:
            st.write(f"下次采集时间（UTC）　{status['next_run']:%Y-%m-%d %H:%M:%S}")
        st.text(f"采集设备　{'、'.join(plan.backends)}\n固定种子　{plan.seed}")
        st.caption(f"每 {plan.minutes} 分钟 · 每条线路 {plan.shots} shots · {DISPLAY_VALUES[plan.mode]}")
        st.button("停止定时采集", on_click=collector.stop, disabled=not status["running"],
                  key="schedule_stop", type="primary")
        st.caption("停止后结束本地轮询，不再提交新任务。已提交的云端任务不会取消，可稍后恢复或补传。")
    else:
        if plan:
            st.success("定时采集已停止。")
        st.caption("选择一台或多台设备，各轮使用同一个固定种子。")
        names = st.multiselect("采集设备", device_names, placeholder="请选择真机", key="schedule_devices")
        interval, unit, seed_col = st.columns([1, 1, 2])
        minutes = plan.minutes if plan else 720
        use_hours = minutes % 60 == 0
        interval.number_input("采集间隔", min_value=1, value=minutes // 60 if use_hours else minutes,
                              step=1, key="schedule_interval")
        unit.selectbox("间隔单位", ["小时", "分钟"], index=0 if use_hours else 1, key="schedule_unit")
        default_seed = plan.seed if plan else os.getenv("QDNA_SEED") or "qdna-baseline-01"
        seed = seed_col.text_input("固定种子", value=default_seed, key="schedule_seed")
        sampling, submit = st.columns(2)
        sampling.slider("每条线路采样次数", 256, 1024, plan.shots if plan else 1024, 64, key="schedule_shots")
        mode = submit.selectbox("定时提交方式", ["batch", "per_circuit"],
                                index=1 if plan and plan.mode == "per_circuit" else 0,
                                format_func=DISPLAY_VALUES.get, key="schedule_mode")
        now = st.checkbox("启动后立即采集首轮", key="schedule_now")
        if not connected or not device_names:
            st.warning("未连接可用真机，请检查连接设置后刷新页面。")
        if names:
            jobs = len(names) * (1 if mode == "batch" else 12)
            timing = "立即采集首轮" if now else "等待一个间隔后采集首轮"
            st.info(f"{timing}。每轮依次采集 {len(names)} 台设备，预计提交 {jobs} 个真机任务，持续消耗额度。")
        st.button("启动定时采集", key="schedule_start", type="primary", on_click=_start_collection,
                  disabled=not connected or not names or not seed.strip())
    if status["history"]:
        st.markdown("**最近采集记录**")
        st.dataframe(pd.DataFrame(status["history"]), hide_index=True, use_container_width=True)


def _import_panel():
    st.subheader("补传本源量子任务结果")
    st.caption("从平台下载已完成任务的 JSON。这里仅在本地核对和存档，不会提交新任务。")
    archived = st.checkbox("同时显示已归档会话（仅核对，不覆盖）")
    choices = {}
    for path in sorted(Path("qdna_jobs").glob("QDNAID*.json"), reverse=True):
        try:
            pending = read_checkpoint(path)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        stored = pending.get("state") == "stored"
        if stored and not archived:
            continue
        ids = [job for job in pending["job_ids"] if job]
        status = "已归档" if stored else "待补传"
        label = f"{status} · {pending['backend']} · {path.stem} · {ids[0]}"
        choices[label] = (path, pending)
    if not choices:
        st.info("本机暂无可补传的任务。请在保存原任务检查点的服务器上操作。")
        return
    chosen = st.selectbox("选择目标会话", list(choices), index=None, placeholder="按会话编号、任务编号或设备查找")
    if not chosen:
        return
    path, pending = choices[chosen]
    ids = pending["job_ids"]
    st.write(f"{DISPLAY_VALUES[pending['submission_mode']]} · 每条线路 {pending['shots']} shots")
    if len(ids) > 1:
        st.text("\n".join(f"线路 {i + 1}　{job or '尚未提交'}" for i, job in enumerate(ids)))
        st.caption("可逐个或一次上传多个已提交任务的文件。未收齐时仅暂存，不会补交剩余线路。")
    else:
        st.caption("请上传包含全部 12 条子任务的同一份 JSON。")
    files = st.file_uploader("选择结果文件", type=["json"], accept_multiple_files=True,
                             key=f"upload_{path.stem}")
    if st.button("核对已有结果" if pending.get("state") == "stored" else "校验并补传",
                 disabled=not files, type="primary"):
        try:
            message = import_results(path, (file.getvalue() for file in files))
        except Exception as exc:
            st.error(devices.safe_error(exc))
        else:
            st.success(message)


# -------------------- UI --------------------
st.set_page_config(page_title="QDNA-ID 量子设备认证仪表盘", layout="wide")

st.title("QDNA-ID：量子设备原生认证")
st.markdown(
    "**原作者：** Osamah N. Neamah &nbsp;&nbsp;|&nbsp;&nbsp; "
    "**所属机构：** 土耳其卡拉比克大学研究生院机电工程系",
)
st.markdown(
    "量子溯源仪表盘：将设备的物理行为与"
    "可通过密码学验证的签名指纹关联起来。"
    "**连接物理量子行为与数字验证的完整信任链。**"
)

with st.expander("关于 QDNA-ID（理念与联系方式）", expanded=True):
    st.markdown(
        """
**QDNA-ID** 将量子设备的物理行为与可数字验证的记录相结合，
为每次设备运行生成可测量、带密码学签名的指纹。

**主要特点：** 将量子相关性验证（CHSH）→ 特征提取 → 数字签名与时间戳
→ 独立验证与分类整合到同一工作流。

**适用领域：** 学术研究、量子安全与密码学、量子云服务、Web3 溯源和科学可重复性研究。

**项目状态：** 🚧 *概念验证（PoC）*。后续计划包括模型、验证 API 和云平台集成。

**联系方式：**
- 原作者：*Osamah N. Neamah*
- 所属机构：*卡拉比克大学量子溯源研究团队*
- 电子邮箱：[osamannehme@gmail.com](mailto:osamannehme@gmail.com)
- LinkedIn：[linkedin.com/in/osamah-n-neamah-b2774118b](https://www.linkedin.com/in/osamah-n-neamah-b2774118b)
- 网站：qdnaid.org（筹备中）

**© 2025 QDNA-ID — 学术概念验证许可。未经授权不得用于商业用途。**
        """
    )

# -------------------- Sidebar: Connection (token-only) --------------------
st.sidebar.header("连接设置")

try:
    hmac_ready = bool(load_hmac_key())
    st.sidebar.caption("HMAC-SHA256：已配置，新实验自动签名。" if hmac_ready
                       else "HMAC-SHA256：未配置。")
except RuntimeError as exc:
    st.sidebar.error(f"HMAC 配置错误：{exc}")
token_present = bool(devices.api_key())
if not token_present:
    st.sidebar.error("未配置 QC_API。请设置本源量子 API 密钥后刷新页面。")
if st.sidebar.button("诊断连接"):
    try:
        info = devices.diagnose_connection()
        st.sidebar.success("诊断信息已获取")
        st.sidebar.json(_display_json(info))
    except Exception as e:
        st.sidebar.error(f"连接诊断失败： {e}")

# -------------------- Sidebar: Devices --------------------
st.sidebar.header("可用的本源量子设备")
try:
    devs = devices.list_real_devices()
    if not devs:
        st.sidebar.error("未发现可用真机，请检查 QC_API（参见上方连接设置）。")
    else:
        for d in devs:
            st.sidebar.write(f"- **{d['name']}** · 比特数： {d['num_qubits']}")
except Exception as e:
    st.sidebar.error(devices.safe_error(e))
    devs = []

# -------------------- Sidebar: Run --------------------
st.sidebar.header("真机实验")
shots = st.sidebar.slider("每条线路的采样次数（shots）", 256, 1024, 1024, 64)
submission_mode = st.sidebar.selectbox("提交方式", ["batch", "per_circuit"],
                                      format_func=lambda mode: "批量提交（一次提交全部线路）" if mode == "batch" else "逐线路提交（兼容模式）")
fixed_seed = st.sidebar.text_input("线路随机种子（可选）", value=os.environ.get("QDNA_SEED", ""))
options = ["（自动选择）"] + [d["name"] for d in devs]
pick = st.sidebar.selectbox("选择设备", options)
if submission_mode == "batch":
    st.sidebar.caption("一次提交 12 条线路，共用一个任务编号；返回不完整时保留任务并停止。")
    if pick == "PQPUMESH8":
        st.sidebar.warning("该设备曾仅返回 1/12 份计数。可选择逐线路提交，或在平台导出完整结果后补传。")
if st.sidebar.button("运行实验"):
    backend = None if pick == "（自动选择）" else pick
    try:
        with st.spinner("正在等待云端任务完成，无默认超时。如需补传，可另开一个仪表盘页面。"):
            out = run_session_on_hardware(backend=backend, shots=shots, seed=fixed_seed or None,
                                          submission_mode=submission_mode)
    except Exception as exc:
        st.error(devices.safe_error(exc))
        st.stop()
    st.success(f"实验已完成，设备： {out['selected_backend']}")
    col1, col2, col3 = st.columns(3)
    with col1:
        st.metric("设备", out["selected_backend"])
    with col2:
        st.metric("每条线路的采样次数（shots）", out["raw"]["shots"])
    with col3:
        st.metric("CHSH S 值", f"{out['features'].get('chsh_S', '—')}")
    st.caption("实验数据已保存至 qdna_sessions/<设备>/QDNAID..._{raw|features|sign}.json")
    st.caption(f"本源量子任务编号： {out['raw']['provenance']['execution']['job_id']}")

st.markdown("---")

# Tabs
tab_overview, tab_schedule, tab_import, tab_analytics, tab_compare, tab_fingerprint, tab_verify = st.tabs(
    ["总览", "定时任务", "结果补传", "时序分析", "设备比较", "指纹与识别", "完整性验证"]
)

with tab_import:
    _import_panel()

with tab_schedule:
    _schedule_panel([d["name"] for d in devs], token_present)

# -------------------- Overview --------------------
with tab_overview:
    st.subheader("设备与实验会话")
    backends = _backend_dirs()
    if not backends:
        st.info("暂无已保存的实验会话。运行实验后可查看分析结果。")
    else:
        summary = []
        for b in backends:
            base = os.path.join(ROOT, b)
            n = len([f for f in os.listdir(base) if f.endswith("_raw.json")])
            summary.append({"backend": b, "sessions": n})
        st.table(_display_frame(pd.DataFrame(summary).sort_values("sessions", ascending=False).reset_index(drop=True)))

# -------------------- Analytics (time-series) --------------------
with tab_analytics:
    st.subheader("设备指标时序分析")
    backends = _backend_dirs()
    if not backends:
        st.info("暂无可分析的数据。")
    else:
        b = st.selectbox("选择待分析设备", backends, index=0, key="analytics_backend")
        df = _load_features_df(b)
        if df.empty:
            st.warning(f"设备“{b}”暂无特征数据。")
        else:
            df["timestamp"] = pd.to_datetime(df["timestamp"])

            c1, c2, c3 = st.columns([2, 2, 1])
            with c1:
                metrics = st.multiselect("分析指标", FEATURE_KEYS_ORDERED, default=DEFAULT_METRICS, format_func=_label)

            min_ts_pd = df["timestamp"].min()
            max_ts_pd = df["timestamp"].max()
            min_ts = pd.to_datetime(min_ts_pd).to_pydatetime()
            max_ts = pd.to_datetime(max_ts_pd).to_pydatetime()
            if min_ts == max_ts:
                default_start = min_ts - dt.timedelta(minutes=1)
                default_end   = max_ts + dt.timedelta(minutes=1)
                slider_min    = default_start
                slider_max    = default_end
            else:
                default_start = min_ts
                default_end   = max_ts
                slider_min    = min_ts
                slider_max    = max_ts

            with c2:
                start, end = st.slider(
                    "时间范围（UTC）",
                    min_value=slider_min,
                    max_value=slider_max,
                    value=(default_start, default_end),
                    format="YYYY-MM-DD HH:mm",
                )
            with c3:
                show_points = st.checkbox("显示最近会话的指标值", value=True)

            mask = (df["timestamp"] >= pd.to_datetime(start)) & (df["timestamp"] <= pd.to_datetime(end))
            view = df.loc[mask].copy()

            if view.empty:
                st.info("所选时间范围内没有实验会话。")
            else:
                view = view.set_index("timestamp")
                if "chsh_S" in view.columns:
                    last_S = view["chsh_S"].dropna().tail(1)
                    if not last_S.empty:
                        s_val = last_S.iloc[0]
                        color = "🟢" if abs(s_val) > 2.0 else "🟠" if abs(s_val) >= 1.8 else "🔴"
                        st.markdown(f"**最新 CHSH S 值：** {color} `{s_val:.3f}`  （点估计判据：|S| > 2）")

                for m in metrics:
                    if m in view.columns:
                        st.markdown(f"**{_label(m)}**")
                        st.line_chart(_display_frame(view[[m]]))
                if show_points:
                    st.markdown("**最近会话的指标值**")
                    latest = df.sort_values("timestamp", ascending=False).head(10)
                    st.dataframe(_display_frame(latest[["timestamp", "qdna_id"] + metrics].reset_index(drop=True)))

# -------------------- Compare devices --------------------
with tab_compare:
    st.subheader("跨设备比较")
    all_data = _load_all_features()
    all_backends = list(all_data.keys())
    if len(all_backends) < 2:
        st.info("至少需要两台设备的实验数据才能进行比较。")
    else:
        c1, c2 = st.columns(2)
        with c1:
            b1 = st.selectbox("设备 A", all_backends, index=0, key="cmp_a")
            df1 = all_data[b1].copy()
            df1["timestamp"] = pd.to_datetime(df1["timestamp"])
        with c2:
            b2 = st.selectbox("设备 B", all_backends, index=1, key="cmp_b")
            df2 = all_data[b2].copy()
            df2["timestamp"] = pd.to_datetime(df2["timestamp"])

        metrics = st.multiselect("选择比较指标", FEATURE_KEYS_ORDERED, default=DEFAULT_METRICS, format_func=_label, key="cmp_metrics")

        N = st.slider("显示最近多少次会话", 5, 50, 10, key="cmp_n")
        colA, colB = st.columns(2)
        with colA:
            st.markdown(f"**{b1} ——最近 {N} 次会话**")
            st.dataframe(_display_frame(df1.sort_values("timestamp", ascending=False).head(N)[["timestamp","qdna_id"] + metrics]))
        with colB:
            st.markdown(f"**{b2} ——最近 {N} 次会话**")
            st.dataframe(_display_frame(df2.sort_values("timestamp", ascending=False).head(N)[["timestamp","qdna_id"] + metrics]))

        fp1, map1 = _robust_fingerprint(df1, FEATURE_KEYS_ORDERED, agg=FINGERPRINT_AGG)
        fp2, map2 = _robust_fingerprint(df2, FEATURE_KEYS_ORDERED, agg=FINGERPRINT_AGG)

        sim_cos = _cosine_similarity(fp1, fp2)
        dist_eu = _euclidean_distance(fp1, fp2)

        st.markdown("**设备指纹（稳健聚合）**")
        fp_df = pd.DataFrame({
            "metric": [_label(k) for k in FEATURE_KEYS_ORDERED],
            f"{b1}_fp": [map1[k] for k in FEATURE_KEYS_ORDERED],
            f"{b2}_fp": [map2[k] for k in FEATURE_KEYS_ORDERED],
        })
        st.dataframe(_display_frame(fp_df))

        st.metric("余弦相似度（A 与 B）", "—" if np.isnan(sim_cos) else f"{sim_cos:.4f}")
        st.metric("欧氏距离（A 与 B）", "—" if np.isnan(dist_eu) else f"{dist_eu:.4f}")

# -------------------- Fingerprint & Identify --------------------
with tab_fingerprint:
    st.subheader("设备指纹与会话识别")

    all_data = _load_all_features()
    if not all_data:
        st.info("暂无可用于生成设备指纹的数据。")
    else:
        fps: Dict[str, np.ndarray] = {}
        stats_rows = []
        for b, dfb in all_data.items():
            count_sessions = len(dfb)
            fp_vec, fp_map = _robust_fingerprint(dfb, FEATURE_KEYS_ORDERED, agg=FINGERPRINT_AGG)
            fps[b] = fp_vec
            have_enough = count_sessions >= MIN_SESSIONS_FOR_FINGERPRINT
            stats_rows.append({
                "backend": b,
                "sessions": count_sessions,
                "fingerprint_ready": have_enough,
                **{f"fp_{k}": fp_map[k] for k in FEATURE_KEYS_ORDERED}
            })
        st.markdown("**设备指纹（基于历史会话计算）**")
        st.dataframe(_display_frame(pd.DataFrame(stats_rows).sort_values(["fingerprint_ready","sessions","backend"], ascending=[False, False, True])))

        st.markdown("---")
        st.subheader("识别实验会话最可能来自的设备")

        b_choices = list(all_data.keys())
        b_pick = st.selectbox("选择目标会话所在的设备", b_choices, index=0, key="id_backend")
        base = os.path.join(ROOT, b_pick)
        feat_files = sorted([f for f in os.listdir(base) if f.endswith("_features.json")])
        ids = [f.replace("_features.json", "") for f in feat_files]
        q_pick = st.selectbox("选择目标会话编号（QDNAID）", ids, index=0 if ids else None, placeholder="请选择会话", key="id_qdna")

        if ids and q_pick:
            try:
                with open(os.path.join(base, f"{q_pick}_features.json"), "r") as f:
                    obj = json.load(f)
                feats_map = (obj or {}).get("features", {})
                target_vec = np.array([feats_map.get(k, np.nan) for k in FEATURE_KEYS_ORDERED], dtype=float)
                id_df = _identify_session_device(target_vec, fps)
                st.dataframe(_display_frame(id_df))
                if not id_df.empty and not id_df["cosine_sim"].isna().all():
                    best = id_df.sort_values(["cosine_sim", "euclidean"], ascending=[False, True]).iloc[0]
                    st.success(f"最相似的候选设备： **{best['backend']}** "
                               f"（余弦相似度={best['cosine_sim']:.4f}，欧氏距离={best['euclidean']:.4f}）")
                else:
                    st.warning("指纹或可比较的特征不足，暂时无法判断。")
            except Exception as e:
                st.error(f"无法加载会话 {q_pick} 的特征： {e}")

# -------------------- Verification --------------------
with tab_verify:
    st.subheader("完整性验证")
    backends = _backend_dirs()
    if not backends:
        st.info("暂无可验证的已保存会话。")
    else:
        b = st.selectbox("选择待验证设备", backends, index=0, key="verify_backend")
        base = os.path.join(ROOT, b)
        raw_files = sorted([f for f in os.listdir(base) if f.endswith("_raw.json")])
        ids = [f.replace("_raw.json", "") for f in raw_files]
        c1, c2 = st.columns([2, 1])
        with c1:
            q = st.selectbox("选择待验证的会话编号（单次验证）", [""] + ids)
        with c2:
            if st.button("验证该设备的全部会话"):
                with st.spinner("正在验证全部会话……"):
                    dfv = _verify_all(b)
                st.success("验证完成")
                st.dataframe(_display_frame(dfv[["qdna_id", "ok", "hmac", "rsa", "provenance"]]))
        if q:
            with st.spinner(f"正在验证会话 {q}……"):
                res = _verify_one(b, q)
            st.json(_display_json(res))
