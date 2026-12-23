#!/usr/bin/env python3
"""Generate unified Qualcomm CLO + dada-aosp repo manifests."""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable, Sequence

EXCLUDED_EXACT_PATHS = frozenset({
    "device/qcom/blair",
    "device/qcom/common",
    "vendor/qcom/opensource/wlan/utils/sigma-dut",
    "vendor/qcom/opensource/location",
    "vendor/qcom/opensource/data-eth",
    "hardware/qcom/gps",
    "vendor/qcom/opensource/touch-drivers",
    "vendor/st/opensource/eSE-driver",
    "vendor/qcom/opensource/wlan/qcacld-3.0",
    "vendor/qcom/opensource/spu-kernel",
    "vendor/qcom/opensource/graphics-kernel",
    "vendor/qcom/opensource/data-kernel",
    "device/qcom/kalama",
    "device/qcom/lahaina",
    "device/qcom/pineapple",
    "device/qcom/taro",
    "meta-qti-display",
    "packages/apps/Gallery2",
    "shortcut-fe",
    "vendor/codeaurora/packages/apps/SnapdragonCamera",
    "vendor/st/opensource/halimpl",
    "vendor/codeaurora/commonsys/packages/apps/SoundRecorder",
    "vendor/qcom/opensource/commonsys/fm",
    "vendor/qcom/opensource/commonsys/cryptfs_hw",
    "vendor/qcom/opensource/commonsys/wifi",
    "vendor/st/opensource/keymaster",
})

EXCLUDED_PATH_PREFIXES = (
    "disregard/",
    "poky/",
    "vendor/nxp/opensource/",
)

EXCLUDED_PATH_SUFFIXES = (
    "-test",
    "/test",
)


def is_excluded_project_path(project_path: str) -> bool:
    if project_path in EXCLUDED_EXACT_PATHS:
        return True
    if any(project_path.startswith(prefix) for prefix in EXCLUDED_PATH_PREFIXES):
        return True
    if any(project_path.endswith(suffix) for suffix in EXCLUDED_PATH_SUFFIXES):
        return True
    return False


def fetch_url_text(url: str, retries: int = 4) -> str:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "dada-aosp-builder/1.0"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except Exception as err:
            last_err = err
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {url}: {last_err}") from last_err


def fetch_clo_manifest_file(proj_path: str, file_path: str, ref: str) -> str:
    ep = urllib.parse.quote(proj_path, safe="")
    ef = urllib.parse.quote(file_path, safe="")
    er = urllib.parse.quote(ref, safe="")
    url = f"https://git.codelinaro.org/api/v4/projects/{ep}/repository/files/{ef}/raw?ref={er}"
    return fetch_url_text(url)


def resolve_techpack_xml_filename(proj_path: str, tag: str) -> str:
    ep = urllib.parse.quote(proj_path, safe="")
    et = urllib.parse.quote(tag, safe="")
    commit = json.loads(
        fetch_url_text(f"https://git.codelinaro.org/api/v4/projects/{ep}/repository/commits/{et}")
    )
    title = commit.get("title", "").strip()
    if title.endswith(".xml"):
        return title
    diff = json.loads(
        fetch_url_text(f"https://git.codelinaro.org/api/v4/projects/{ep}/repository/commits/{et}/diff")
    )
    for entry in diff:
        new_path = entry.get("new_path", "")
        if new_path.endswith(".xml"):
            return new_path
    raise RuntimeError(f"Could not resolve XML filename for {proj_path}@{tag}")


def _extract_projects(source_name: str, xml_text: str) -> list[tuple[str, dict[str, str], list[ET.Element]]]:
    root = ET.fromstring(xml_text)
    remotes: dict[str, str] = {}
    for rem in root.findall("remote"):
        remotes[rem.attrib["name"]] = rem.attrib.get("fetch", "")
    default_el = root.find("default")
    default_remote = default_el.attrib.get("remote", "clo-la") if default_el is not None else "clo-la"

    extracted: list[tuple[str, dict[str, str], list[ET.Element]]] = []
    for proj in root.findall("project"):
        path = proj.attrib.get("path", proj.attrib["name"])
        if is_excluded_project_path(path):
            continue
        attrib = dict(proj.attrib)
        attrib["path"] = path
        remote_name = attrib.get("remote", default_remote)
        fetch_url = remotes.get(remote_name, "")
        if "qsdk" in fetch_url or remote_name == "clo-qsdk":
            attrib["remote"] = "clo-qsdk"
        else:
            attrib["remote"] = "clo-la"
        # Strip leading clo/la/ if a techpack manifest hardcodes it
        if attrib["name"].startswith("clo/la/"):
            attrib["name"] = attrib["name"][len("clo/la/"):]
        children = [child for child in proj if child.tag in ("copyfile", "linkfile")]
        extracted.append((source_name, attrib, children))
    return extracted


def build_unified_manifest_xml(
    manifest_sources: Sequence[tuple[str, str]],
    dada_org: str,
    manifest_branch: str,
    clo_qssi_tag: str,
    clo_vendor_tag: str,
    clo_server: str = "https://git.codelinaro.org/clo/la",
    clo_qsdk_server: str = "https://git.codelinaro.org/clo/qsdk",
) -> str:
    seen_paths: dict[str, str] = {}
    merged_projects: list[tuple[str, dict[str, str], list[ET.Element]]] = []

    for source_name, xml_text in manifest_sources:
        for src, attrib, children in _extract_projects(source_name, xml_text):
            path = attrib["path"]
            if path in seen_paths:
                raise ValueError(
                    f"Duplicate project path '{path}' in '{src}' (already defined in '{seen_paths[path]}')"
                )
            seen_paths[path] = src
            merged_projects.append((src, attrib, children))

    dada_projects = [
        ("dada-aosp", {"path": "device/xiaomi/dada", "name": "device_xiaomi_dada", "remote": "dada-aosp", "revision": manifest_branch}, []),
        ("dada-aosp", {"path": "hardware/xiaomi", "name": "hardware_xiaomi", "remote": "dada-aosp", "revision": manifest_branch}, []),
    ]
    for src, attrib, children in dada_projects:
        path = attrib["path"]
        if path in seen_paths:
            raise ValueError(f"dada-aosp path '{path}' conflicts with '{seen_paths[path]}'")
        seen_paths[path] = src
        merged_projects.append((src, attrib, children))

    root = ET.Element("manifest")
    root.append(ET.Comment(f" Generated by dada-aosp/builder bump_clo_manifest.py "))
    root.append(ET.Comment(f" CLO QSSI:   {clo_qssi_tag} "))
    root.append(ET.Comment(f" CLO VENDOR: {clo_vendor_tag} "))

    ET.SubElement(root, "remote", {"name": "clo-la", "fetch": clo_server})
    ET.SubElement(root, "remote", {"name": "clo-qsdk", "fetch": clo_qsdk_server})
    ET.SubElement(root, "remote", {"name": "dada-aosp", "fetch": f"https://github.com/{dada_org}"})
    ET.SubElement(
        root,
        "default",
        {"remote": "clo-la", "revision": manifest_branch, "sync-c": "true", "sync-tags": "false", "sync-j": "8"},
    )

    merged_projects.sort(key=lambda item: item[1]["path"])
    for _, attrib, children in merged_projects:
        ordered_attrib: dict[str, str] = {}
        for key in ("path", "name", "remote", "revision", "upstream", "groups", "clone-depth"):
            if key in attrib:
                ordered_attrib[key] = attrib[key]
        for key, value in attrib.items():
            if key not in ordered_attrib:
                ordered_attrib[key] = value
        proj_el = ET.SubElement(root, "project", ordered_attrib)
        for child in children:
            proj_el.append(child)

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def build_kernel_manifest_xml(dada_org: str, manifest_branch: str) -> str:
    root = ET.Element("manifest")
    root.append(ET.Comment(" Sibling kernel workspace (kept outside AOSP Soong scan tree) "))
    ET.SubElement(root, "remote", {"name": "dada-aosp", "fetch": f"https://github.com/{dada_org}"})
    ET.SubElement(
        root,
        "default",
        {"remote": "dada-aosp", "revision": manifest_branch, "sync-c": "true", "sync-tags": "false", "sync-j": "4"},
    )
    for path, name in (
        ("sm8750", "kernel_xiaomi_sm8750"),
        ("sm8750-devicetrees", "kernel_xiaomi_sm8750-devicetrees"),
        ("sm8750-modules", "kernel_xiaomi_sm8750-modules"),
    ):
        ET.SubElement(root, "project", {"path": path, "name": name})
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def fetch_live_clo_sources(clo_qssi_tag: str, clo_vendor_tag: str) -> tuple[list[tuple[str, str]], list[dict[str, str]]]:
    print(f"[INFO] Fetching QSSI manifest {clo_qssi_tag} ...")
    qssi_xml = fetch_clo_manifest_file("clo/la/la/system/manifest", f"{clo_qssi_tag}.xml", clo_qssi_tag)
    print(f"[INFO] Fetching VENDOR manifest {clo_vendor_tag} ...")
    vendor_xml = fetch_clo_manifest_file("clo/la/la/vendor/manifest", f"{clo_vendor_tag}.xml", clo_vendor_tag)

    sources: list[tuple[str, str]] = [("qssi", qssi_xml), ("vendor", vendor_xml)]
    techpack_records: list[dict[str, str]] = []

    vroot = ET.fromstring(vendor_xml)
    refs = vroot.find("refs")
    if refs is not None:
        for img in refs:
            name = img.attrib["name"]
            project = img.attrib["project"]
            tag = img.attrib["tag"]
            if project.endswith("la/system/manifest") or project.endswith("kernelplatform/manifest"):
                techpack_records.append({"name": name, "project": project, "tag": tag, "included": "ref_only"})
                continue
            full_proj = f"clo/la/{project}"
            xml_file = resolve_techpack_xml_filename(full_proj, tag)
            print(f"[INFO] Fetching techpack {name} ({xml_file}) ...")
            tp_xml = fetch_clo_manifest_file(full_proj, xml_file, tag)
            sources.append((name, tp_xml))
            techpack_records.append({"name": name, "project": project, "tag": tag, "xml": xml_file, "included": "yes"})
    return sources, techpack_records


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate locked CLO + dada-aosp repo manifests.")
    parser.add_argument("--qssi-tag", required=True)
    parser.add_argument("--vendor-tag", required=True)
    parser.add_argument("--dada-org", default="dada-aosp")
    parser.add_argument("--branch", default="clo-17")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(list(argv) if argv is not None else None)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    sources, tp_records = fetch_live_clo_sources(args.qssi_tag, args.vendor_tag)
    unified_xml = build_unified_manifest_xml(
        manifest_sources=sources,
        dada_org=args.dada_org,
        manifest_branch=args.branch,
        clo_qssi_tag=args.qssi_tag,
        clo_vendor_tag=args.vendor_tag,
    )
    kernel_xml = build_kernel_manifest_xml(args.dada_org, args.branch)

    (out_dir / "default.xml").write_text(unified_xml, encoding="utf-8")
    (out_dir / "kernel.xml").write_text(kernel_xml, encoding="utf-8")
    (out_dir / "clo-lock.json").write_text(
        json.dumps(
            {
                "clo_qssi_tag": args.qssi_tag,
                "clo_vendor_tag": args.vendor_tag,
                "dada_org": args.dada_org,
                "manifest_branch": args.branch,
                "techpacks": tp_records,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    proj_count = len(ET.fromstring(unified_xml).findall("project"))
    print(f"[INFO] Wrote {out_dir / 'default.xml'} ({proj_count} projects, 0 overlaps) and kernel.xml")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
