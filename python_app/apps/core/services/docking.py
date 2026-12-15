"""Sequential rigid-receptor docking; file names used by the CLI are server-generated."""
import math
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from celery import shared_task
from django.core.files import File
from django.core.files.storage import default_storage
from django.utils import timezone

from apps.core.models import AnalysisTask


WATER_RESIDUES = {"HOH", "WAT", "H2O", "DOD", "D2O", "TIP", "TIP3", "TIP3P", "SOL", "OH2"}
CRYSTAL_ADDITIVES = {
    "SO4", "PO4", "PO3", "PO2", "NO3", "NO2", "NH4", "GOL", "EDO", "PEG", "PGE",
    "PG4", "P4G", "P6G", "1PE", "2PE", "DMS", "DMSO", "MPD", "IPA", "EOH", "MOH",
    "MES", "TRS", "HEP", "BME", "BOG", "C8E", "ACT", "ACY", "ACE", "CIT", "FMT",
    "TAR", "MAL", "SUC", "IMD", "IOD", "SCN", "GUA", "URE", "SO3",
}
METAL_IONS = {
    "ZN", "ZN2", "MG", "MG2", "MN", "MN2", "MN3", "CA", "CA2", "FE", "FE2", "FE3",
    "CU", "CU1", "CU2", "CO", "CO2", "NI", "NI2", "CD", "CD2", "HG", "MO", "W", "V",
    "CR", "K", "NA",
}
COFACTORS = {
    "HEM", "HEC", "FAD", "FMN", "NAD", "NAP", "NADP", "NAI", "PLP", "PMP", "TPP",
    "SAM", "SAH", "COA", "ACO", "H4B", "BH4", "PQQ", "FES", "SF4", "FS4", "CBL",
    "B12", "GSH", "GSS",
}
MODIFIED_RESIDUES = {
    "MSE", "SEC", "PYL", "SEP", "TPO", "PTR", "CSO", "CME", "HYP", "MLY", "KCX",
    "LLP", "PCA", "NAG", "NDG", "BMA", "MAN", "FUC", "GAL", "GLC", "SIA", "NGA",
}
RETAINED_HETERO_RESIDUES = METAL_IONS | COFACTORS | MODIFIED_RESIDUES


def residue_key(line):
    return (line[21:22], line[22:26], line[26:27], line[17:20].strip().upper())


def atom_serial(line):
    try:
        return int(line[6:11])
    except ValueError:
        return None


def occupancy(line):
    try:
        return float(line[54:60])
    except ValueError:
        return 0.0


def clean_receptor_file(source, work):
    lines = source.read_text("ascii", errors="replace").splitlines()
    atom_records = [line for line in lines if line.startswith(("ATOM  ", "HETATM"))]
    classifications = {}
    alternates = {}
    for line in atom_records:
        resname = line[17:20].strip().upper()
        record = line[:6].strip()
        key = residue_key(line)
        category = None
        if resname in WATER_RESIDUES:
            category = "water"
        elif resname in CRYSTAL_ADDITIVES:
            category = "additive"
        elif record == "HETATM" and resname not in RETAINED_HETERO_RESIDUES:
            category = "other"
        if category:
            classifications[key] = category
            continue
        altloc = line[16:17].strip()
        if altloc:
            alternates.setdefault(key, {}).setdefault(altloc, 0.0)
            alternates[key][altloc] += max(occupancy(line), 0.0)

    selected_altloc = {}
    for key, weights in alternates.items():
        selected_altloc[key] = min(weights, key=lambda label: (-weights[label], label != "A", label))

    removed_serials = set()
    removed_residues = {"water": set(), "additive": set(), "other": set()}
    retained_hetero = set()
    alternate_count = 0
    output_lines = []
    for line in lines:
        record = line[:6].strip()
        if record in {"ATOM", "HETATM"}:
            key = residue_key(line)
            category = classifications.get(key)
            if category:
                removed_residues[category].add(key)
                serial = atom_serial(line)
                if serial is not None:
                    removed_serials.add(serial)
                continue
            altloc = line[16:17].strip()
            if altloc and altloc != selected_altloc.get(key):
                alternate_count += 1
                serial = atom_serial(line)
                if serial is not None:
                    removed_serials.add(serial)
                continue
            output_lines.append(line)
            if record == "HETATM":
                retained_hetero.add(key)
            continue
        if record in {"ANISOU", "SIGATM", "SIGUIJ"} and atom_serial(line) in removed_serials:
            continue
        if record == "CONECT":
            fields = [line[offset:offset + 5] for offset in range(6, len(line), 5)]
            serials = []
            for field in fields:
                try:
                    serials.append(int(field))
                except ValueError:
                    pass
            if serials and serials[0] in removed_serials:
                continue
            kept = [serial for serial in serials if serial not in removed_serials]
            if len(kept) < 2:
                continue
            line = "CONECT" + "".join(f"{serial:5d}" for serial in kept)
        output_lines.append(line)

    cleaned = work / (source.stem + "-cleaned" + source.suffix.lower())
    cleaned.write_text("\n".join(output_lines) + "\n", encoding="ascii", errors="replace")
    if not output_lines or not any(line.startswith(("ATOM  ", "HETATM")) for line in output_lines):
        raise ValueError("自动清理后没有受体原子；请关闭自动清理或检查结构文件。")
    return cleaned, {
        "automaticCleanup": True,
        "waterResiduesRemoved": len(removed_residues["water"]),
        "additiveResiduesRemoved": len(removed_residues["additive"]),
        "otherHeteroResiduesRemoved": len(removed_residues["other"]),
        "alternateAtomsRemoved": alternate_count,
        "retainedHeteroResidues": len(retained_hetero),
        "removedAtoms": len(removed_serials),
    }


def command(args, timeout):
    try:
        proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace", timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("计算超时，请检查结构或缩小搜索盒。") from exc
    if proc.returncode:
        detail = proc.stdout.strip().splitlines()
        raise ValueError(detail[-1][:240] if detail else "结构处理失败。")
    return proc.stdout


def prepare(key, work, stem, rigid=False, clean_receptor=False, cleanup_summary=None):
    source = work / (stem + Path(key).suffix.lower())
    with default_storage.open(key, "rb") as uploaded, source.open("wb") as out:
        shutil.copyfileobj(uploaded, out)
    lines = source.read_text("ascii", errors="replace").splitlines()
    if sum(line.startswith("MODEL ") for line in lines) > 1 or sum(line == "$$$$" for line in lines) > 1:
        raise ValueError("每个文件只能包含一个结构。")
    if rigid and clean_receptor:
        source, summary = clean_receptor_file(source, work)
        if cleanup_summary is not None:
            cleanup_summary.update(summary)
    elif rigid and cleanup_summary is not None:
        cleanup_summary.update({
            "automaticCleanup": False,
            "waterResiduesRemoved": 0,
            "additiveResiduesRemoved": 0,
            "otherHeteroResiduesRemoved": 0,
            "alternateAtomsRemoved": 0,
            "retainedHeteroResidues": sum(line.startswith("HETATM") for line in lines),
            "removedAtoms": 0,
        })
    if source.suffix == ".pdbqt":
        prepared = source
    else:
        prepared = work / (stem + ".pdbqt")
        flags = ["-xr"] if rigid else []
        log = command(["obabel", str(source), "-O", str(prepared), "-h", "--partialcharge", "gasteiger", *flags], 90)
        if "1 molecule converted" not in log:
            raise ValueError("无法转换为单一三维结构，请检查文件。")
    records = prepared.read_text("ascii", errors="replace").splitlines()
    atoms = [line for line in records if line.startswith(("ATOM  ", "HETATM"))]
    if not atoms or (not rigid and len(atoms) > 300):
        raise ValueError("结构缺少原子，或配体超过 300 个原子。")
    if not rigid and records.count("ROOT") != 1:
        raise ValueError("每个配体文件须包含一个配体。")
    return prepared


def dock_one(receptor, ligand_key, root, index, box, store_dir):
    ligand = prepare(ligand_key, root, f"ligand{index}")
    pose = root / f"pose{index}.pdbqt"
    args = ["vina", "--receptor", str(receptor), "--ligand", str(ligand), "--out", str(pose),
            "--cpu", "1", "--seed", "20261212", "--exhaustiveness", "8", "--num_modes", "9"]
    for name, value in box.items():
        args.extend(["--" + name, str(value)])
    command(args, 600)
    scores = [float(line.split()[3]) for line in pose.read_text().splitlines()
              if line.startswith("REMARK VINA RESULT:")]
    if not scores or not all(map(math.isfinite, scores)):
        raise ValueError("Vina 未返回有效评分。")
    with pose.open("rb") as handle:
        key = default_storage.save(f"{store_dir}/pose-{index}.pdbqt", File(handle))
    return {"status": "succeeded", "affinity": min(scores), "modes": len(scores), "pose": key}


@shared_task(name="core.dock_batch", soft_time_limit=21600, time_limit=21720)
def dock_batch(pk):
    tasks = AnalysisTask.objects.filter(pk=pk, task_type="docking")
    if not tasks.filter(status="queued").update(status="running", started_at=timezone.now()):
        return
    job = tasks.get()
    params = job.input_parameters
    rows = job.result["ligands"]
    result = {"ligands": rows}
    try:
        result["engine"] = command(["vina", "--version"], 10).strip()[:120]
        with TemporaryDirectory() as temp:
            root = Path(temp)
            preparation = {}
            receptor = prepare(params["receptor"], root, "receptor", rigid=True,
                               clean_receptor=params.get("cleanReceptor", True), cleanup_summary=preparation)
            with receptor.open("rb") as handle:
                prepared_key = default_storage.save(
                    f"{params['directory']}/prepared-receptor.pdbqt", File(handle)
                )
            result["receptorPreparation"] = preparation
            result["preparedReceptor"] = prepared_key
            tasks.update(result=result)
            for index, row in enumerate(rows):
                row["status"] = "running"
                tasks.update(result=result)
                try:
                    row.update(dock_one(receptor, params["files"][index], root, index, params["box"], params["directory"]))
                except (ValueError, OSError) as exc:
                    row.update(status="failed", error=str(exc)[:240])
                tasks.update(result=result, progress=(index + 1) * 100 // len(rows))
        any_success = any(row["status"] == "succeeded" for row in rows)
        status, error = ("succeeded", "") if any_success else ("failed", "全部配体对接失败。")
    except Exception as exc:
        status, error = "failed", str(exc)[:240]
        for row in rows:
            if row["status"] in ("queued", "running"):
                row.update(status="failed", error=error)
    tasks.update(status=status, error_summary=error, result=result, finished_at=timezone.now())
