"""Laboratory report data recorder, statistical aggregator, and multi-format exporter (Markdown, Excel, CSV, JSON).

Provides a structured, user-friendly system for bench researchers to record experimental measurements,
track replicates, compute statistical metrics (Mean, SD, %CV), evaluate QC thresholds, and export
publication-ready reports for Electronic Lab Notebooks (ELN) and lab archives.
"""

from __future__ import annotations
import os
import csv
import json
import math
from datetime import datetime
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple, Any, Union


@dataclass(frozen=True)
class MeasurementRecord:
    sample_id: str
    parameter: str
    value: float
    unit: str
    target_or_expected: Optional[float] = None
    tolerance_pct: Optional[float] = None
    status: str = "PASS"  # PASS, FLAG, FAIL, INFO
    timestamp: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    notes: str = ""

    @property
    def percent_deviation(self) -> Optional[float]:
        if self.target_or_expected is not None and self.target_or_expected != 0:
            return round(((self.value - self.target_or_expected) / self.target_or_expected) * 100.0, 2)
        return None


@dataclass(frozen=True)
class ParameterStatistics:
    sample_id: str
    parameter: str
    unit: str
    count: int
    mean: float
    std_dev: float
    cv_percent: float
    min_value: float
    max_value: float


@dataclass(frozen=True)
class TubeLogRecord:
    """Immutable tube/reagent log entry attached to a LabReport."""

    tube_id: str
    sample_name: str
    sample_type: Optional[str] = None
    alt_names: Tuple[str, ...] = ()
    cycle_number: Optional[str] = None
    sequence: Optional[str] = None
    composition_summary: Optional[str] = None
    box_label: Optional[str] = None
    box_color: Optional[str] = None
    freezer_location: Optional[str] = None
    slot: Optional[str] = None
    volume_ul: Optional[float] = None
    volume_unit: str = "uL"
    concentration_value: Optional[float] = None
    concentration_unit: Optional[str] = None
    mw_da: Optional[float] = None
    ph: Optional[float] = None
    prep_scale: Optional[str] = None
    reference_number: Optional[str] = None
    maker_id: Optional[str] = None
    owner_id: Optional[str] = None
    owner_status: Optional[str] = None
    is_communal: bool = False
    custom_fields: Tuple[Tuple[str, Any], ...] = ()
    notes: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    def __post_init__(self) -> None:
        if isinstance(self.alt_names, str):
            alts = tuple(s.strip() for s in self.alt_names.split("|") if s.strip())
        else:
            alts = tuple(str(s).strip() for s in (self.alt_names or ()) if str(s).strip())
        object.__setattr__(self, "alt_names", alts)
        cf = self.custom_fields
        if isinstance(cf, dict):
            object.__setattr__(self, "custom_fields", tuple((str(k), v) for k, v in cf.items()))
        elif cf is None:
            object.__setattr__(self, "custom_fields", ())
        else:
            object.__setattr__(self, "custom_fields", tuple((str(k), v) for k, v in cf))


def _configure_print_setup(
    ws: Any,
    orientation: str = "landscape",
    title_rows: Optional[str] = None,
    fit_to_width: int = 1,
    fit_to_height: int = 0,
) -> None:
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = fit_to_width
    ws.page_setup.fitToHeight = fit_to_height
    ws.page_setup.orientation = (
        getattr(ws, "ORIENTATION_LANDSCAPE", "landscape")
        if orientation == "landscape"
        else getattr(ws, "ORIENTATION_PORTRAIT", "portrait")
    )
    ws.page_setup.paperSize = getattr(ws, "PAPERSIZE_LETTER", 1)
    ws.page_margins.left = 0.4
    ws.page_margins.right = 0.4
    ws.page_margins.top = 0.5
    ws.page_margins.bottom = 0.5
    if title_rows:
        ws.print_title_rows = title_rows


_apply_print_setup = _configure_print_setup


class LabReport:
    """Electronic lab report session manager for recording and exporting bench data."""

    def __init__(
        self,
        title: str = "Laboratory Experiment Report",
        experimenter: str = "Researcher",
        project: str = "General",
        objective: str = "",
        date: Optional[str] = None,
        owner_id: Optional[str] = None,
        db_path: Optional[str] = None,
        config_path: Optional[str] = None,
    ):
        self.title = title
        self.experimenter = experimenter
        self.project = project
        self.objective = objective
        self.date = date or datetime.now().strftime("%Y-%m-%d %H:%M")
        self.owner_id: Optional[str] = owner_id
        self.owner_name: Optional[str] = None
        self.owner_initials: Optional[str] = None
        self.owner_role: Optional[str] = None
        self.owner_status: Optional[str] = None
        self._user_db_path = db_path
        self._resolve_active_owner(owner_id=owner_id, db_path=db_path, config_path=config_path)
        self.records: List[MeasurementRecord] = []
        self.tubes: List[TubeLogRecord] = []
        self.conclusions: List[str] = []
        self.metadata: Dict[str, Any] = {}

    def _resolve_active_owner(
        self,
        owner_id: Optional[str] = None,
        db_path: Optional[str] = None,
        config_path: Optional[str] = None,
    ) -> None:
        from .lab_users import get_active_user, get_user

        resolved = None
        if owner_id:
            resolved = get_user(owner_id, db_path=db_path)
        elif self.experimenter == "Researcher" or config_path is not None or db_path is not None:
            resolved = get_active_user(db_path=db_path, config_path=config_path)
        if resolved is not None:
            self.owner_id = resolved.user_id
            self.owner_name = resolved.full_name
            self.owner_initials = resolved.initials
            self.owner_role = resolved.role
            self.owner_status = resolved.status_label
            if self.experimenter == "Researcher":
                self.experimenter = resolved.full_name

    def add_record(
        self,
        sample_id: str,
        parameter: str,
        value: float,
        unit: str,
        target: Optional[float] = None,
        tolerance_pct: Optional[float] = None,
        status: Optional[str] = None,
        notes: str = "",
    ) -> MeasurementRecord:
        """Record an experimental measurement with optional QC target and tolerance."""
        val_f = float(value)
        tgt_f = float(target) if target is not None else None

        # Automatic QC status evaluation if target & tolerance provided
        if status is None:
            if tgt_f is not None and tolerance_pct is not None and tgt_f != 0:
                dev = abs((val_f - tgt_f) / tgt_f) * 100.0
                if dev <= tolerance_pct:
                    eval_status = "PASS"
                elif dev <= tolerance_pct * 1.5:
                    eval_status = "FLAG"
                else:
                    eval_status = "FAIL"
            else:
                eval_status = "PASS"
        else:
            eval_status = status.upper()

        rec = MeasurementRecord(
            sample_id=str(sample_id).strip(),
            parameter=str(parameter).strip(),
            value=val_f,
            unit=str(unit).strip(),
            target_or_expected=tgt_f,
            tolerance_pct=tolerance_pct,
            status=eval_status,
            notes=notes.strip(),
        )
        self.records.append(rec)
        return rec

    def record_nanodrop(
        self,
        sample_id: str,
        purity_or_solution_result: Any,
        notes: str = "",
    ) -> List[MeasurementRecord]:
        """Convenience method to log NanoDrop purity or standardized solution results."""
        added = []
        if hasattr(purity_or_solution_result, "a260"):
            res = purity_or_solution_result
            status = "PASS" if getattr(res, "purity_status", "Pure") == "Pure" else "FLAG"
            added.append(self.add_record(sample_id, "A260", res.a260, "AU", notes=notes))
            added.append(self.add_record(sample_id, "A260/A280", res.a260_a280_ratio, "ratio", target=2.0 if "RNA" in getattr(res, "sample_type", "RNA") else 1.8, tolerance_pct=15.0, status=status))
            added.append(self.add_record(sample_id, "A260/A230", res.a260_a230_ratio, "ratio", target=2.1, tolerance_pct=20.0))
            if hasattr(res, "corrected_concentration_ng_ul"):
                added.append(self.add_record(sample_id, "Corrected Concentration", res.corrected_concentration_ng_ul, "ng/µL", notes=f"Purity: {getattr(res, 'purity_status', 'Pure')}"))
        elif hasattr(purity_or_solution_result, "actual_concentration_ng_ul"):
            res = purity_or_solution_result
            added.append(self.add_record(sample_id, "Concentration", res.actual_concentration_ng_ul, "ng/µL", notes=notes))
            added.append(self.add_record(sample_id, "Expected A260", res.expected_nanodrop_a260_sequence_specific, "AU"))
            added.append(self.add_record(sample_id, "Molecular Weight", res.molecular_weight, "Da"))
        return added

    def record_ivt(
        self,
        sample_id: str,
        ivt_result: Any,
        notes: str = "",
    ) -> List[MeasurementRecord]:
        """Convenience method to log IVT yield, efficiency, and reaction stoichiometry."""
        added = []
        res = ivt_result
        added.append(self.add_record(sample_id, "RNA Yield", res.rna_yield_ug, "µg", target=res.theoretical_max_yield_ug, notes=notes))
        added.append(self.add_record(sample_id, "Incorporation Efficiency", res.overall_efficiency_percent, "%", target=100.0))
        added.append(self.add_record(sample_id, "Pyrophosphate (PPi)", res.pyrophosphate_released_ug, "µg"))
        added.append(self.add_record(sample_id, "Free Initial Mg2+", res.free_mg_initial_mm, "mM", notes=f"Initiation: {res.initiation_efficiency_rating}"))
        if hasattr(res, "protons_released_nmol"):
            added.append(self.add_record(sample_id, "Protons Released", res.protons_released_nmol, "nmol"))
        return added

    def record_pcr(
        self,
        sample_id: str,
        pcr_result: Any,
        notes: str = "",
    ) -> List[MeasurementRecord]:
        """Convenience method to log PCR kinetics and amplicon yield."""
        added = []
        res = pcr_result
        added.append(self.add_record(sample_id, "Amplicon Length", float(res.amplicon_length_bp), "bp", notes=notes))
        added.append(self.add_record(sample_id, "Amplicon Yield", res.amplicon_yield_ng, "ng", target=res.theoretical_max_amplicon_ug * 1000.0))
        added.append(self.add_record(sample_id, "PCR Cycles", float(res.cycles_run), "cycles"))
        if res.dntp_exhaustion_cycle:
            added.append(self.add_record(sample_id, "Plateau Cycle", float(res.dntp_exhaustion_cycle), "cycle"))
        return added

    def record_western(
        self,
        sample_id: str,
        band_mw_kda: float,
        intensity_au: float,
        target_kda: Optional[float] = None,
        notes: str = "",
    ) -> List[MeasurementRecord]:
        """Convenience method to log Western blot band sizing and densitometry intensity."""
        added = []
        added.append(self.add_record(sample_id, "Observed MW", float(band_mw_kda), "kDa", target=target_kda, tolerance_pct=10.0 if target_kda else None, notes=notes))
        added.append(self.add_record(sample_id, "Band Densitometry", float(intensity_au), "AU"))
        return added

    def add_conclusion(self, statement: str) -> None:
        """Add a summary takeaway or conclusion to the report."""
        if statement.strip():
            self.conclusions.append(statement.strip())

    def record_tube(
        self,
        tube: Any = None,
        *,
        tube_id: Optional[str] = None,
        sample_name: Optional[str] = None,
        sample_type: Optional[str] = None,
        alt_names: Any = (),
        cycle_number: Optional[str] = None,
        sequence: Optional[str] = None,
        composition_summary: Optional[str] = None,
        box_label: Optional[str] = None,
        box_color: Optional[str] = None,
        freezer_location: Optional[str] = None,
        slot: Optional[str] = None,
        volume_ul: Optional[float] = None,
        volume_unit: str = "uL",
        concentration_value: Optional[float] = None,
        concentration_unit: Optional[str] = None,
        mw_da: Optional[float] = None,
        ph: Optional[float] = None,
        prep_scale: Optional[str] = None,
        reference_number: Optional[str] = None,
        custom_fields: Any = (),
        notes: str = "",
    ) -> TubeLogRecord:
        """Attach a TubeRecord, TubeLogRecord, or tube/reagent entry to this report."""
        if isinstance(tube, TubeLogRecord):
            self.tubes.append(tube)
            return tube
        if tube is not None:
            from .lab_users import get_user
            cf_raw = tube.custom_fields_dict() if hasattr(tube, "custom_fields_dict") else getattr(tube, "custom_fields", ())
            t_owner = getattr(tube, "owner_id", None) or getattr(tube, "owner", None) or self.owner_id
            t_maker = getattr(tube, "maker_id", None) or self.owner_id or t_owner
            t_status: Optional[str] = None
            if t_owner and (self._user_db_path is not None or t_owner == self.owner_id):
                u_rec = get_user(t_owner, db_path=self._user_db_path) if self._user_db_path else None
                t_status = u_rec.status_label if u_rec is not None else self.owner_status
            rec = TubeLogRecord(
                tube_id=str(getattr(tube, "tube_id", "") or tube_id or f"T-{len(self.tubes) + 1}"),
                sample_name=str(getattr(tube, "sample_name", "") or sample_name or "Sample"),
                sample_type=getattr(tube, "sample_type", sample_type),
                alt_names=getattr(tube, "alt_names", alt_names),
                cycle_number=getattr(tube, "cycle_number", cycle_number),
                sequence=getattr(tube, "sequence", sequence),
                composition_summary=getattr(tube, "composition_summary", composition_summary),
                box_label=getattr(tube, "box_label", box_label),
                box_color=getattr(tube, "box_color", box_color),
                freezer_location=getattr(tube, "freezer_location", freezer_location),
                slot=getattr(tube, "slot", slot),
                volume_ul=getattr(tube, "volume_ul", volume_ul),
                volume_unit=getattr(tube, "volume_unit", volume_unit) or "uL",
                concentration_value=getattr(tube, "concentration_value", concentration_value),
                concentration_unit=getattr(tube, "concentration_unit", concentration_unit),
                mw_da=getattr(tube, "effective_mw_da", getattr(tube, "mw_da", mw_da)),
                ph=getattr(tube, "ph", ph),
                prep_scale=getattr(tube, "prep_scale", prep_scale),
                reference_number=getattr(tube, "reference_number", reference_number),
                maker_id=t_maker,
                owner_id=t_owner,
                owner_status=t_status,
                is_communal=bool(getattr(tube, "is_communal", False)),
                custom_fields=cf_raw,
                notes=str(getattr(tube, "notes", None) or notes or ""),
            )
            self.tubes.append(rec)
            return rec

        rec = TubeLogRecord(
            tube_id=str(tube_id or f"T-{len(self.tubes) + 1}"),
            sample_name=str(sample_name or "Sample"),
            sample_type=sample_type,
            alt_names=alt_names,
            cycle_number=cycle_number,
            sequence=sequence,
            composition_summary=composition_summary,
            box_label=box_label,
            box_color=box_color,
            freezer_location=freezer_location,
            slot=slot,
            volume_ul=volume_ul,
            volume_unit=volume_unit,
            concentration_value=concentration_value,
            concentration_unit=concentration_unit,
            mw_da=mw_da,
            ph=ph,
            prep_scale=prep_scale,
            reference_number=reference_number,
            maker_id=self.owner_id,
            owner_id=self.owner_id,
            owner_status=self.owner_status,
            is_communal=bool((sample_type or "").lower() in ("buffer", "loading buffer", "reagent", "media")),
            custom_fields=custom_fields,
            notes=notes,
        )
        self.tubes.append(rec)
        return rec

    def calculate_statistics(
        self,
        sample_id: Optional[str] = None,
        parameter: Optional[str] = None,
    ) -> List[ParameterStatistics]:
        """Compute summary statistics (Mean, SD, %CV, Min, Max) grouped by sample and parameter."""
        grouped: Dict[Tuple[str, str, str], List[float]] = {}
        for r in self.records:
            if sample_id and r.sample_id != sample_id:
                continue
            if parameter and r.parameter != parameter:
                continue
            key = (r.sample_id, r.parameter, r.unit)
            if key not in grouped:
                grouped[key] = []
            grouped[key].append(r.value)

        stats_list = []
        for (s_id, param, unit), vals in grouped.items():
            n = len(vals)
            mean_val = sum(vals) / n
            if n > 1:
                variance = sum((x - mean_val) ** 2 for x in vals) / (n - 1)
                std_dev = math.sqrt(variance)
                cv = (std_dev / mean_val) * 100.0 if mean_val != 0 else 0.0
            else:
                std_dev = 0.0
                cv = 0.0

            stats_list.append(ParameterStatistics(
                sample_id=s_id,
                parameter=param,
                unit=unit,
                count=n,
                mean=round(mean_val, 3),
                std_dev=round(std_dev, 3),
                cv_percent=round(cv, 2),
                min_value=round(min(vals), 3),
                max_value=round(max(vals), 3),
            ))

        return stats_list

    def to_markdown(self, filepath: Optional[str] = None) -> str:
        """Generate a complete, publication-grade Markdown laboratory report."""
        owner_meta_suffix = ""
        if self.owner_id:
            parts = [p for p in (self.owner_initials, self.owner_role, self.owner_status) if p]
            if parts:
                owner_meta_suffix = f" ({', '.join(parts)})"
        lines = [
            f"# 🧪 {self.title}",
            "",
            f"**Researcher:** {self.experimenter}{owner_meta_suffix}  |  **Project:** {self.project}  |  **Date:** {self.date}",
        ]
        if self.objective:
            lines.extend([
                "",
                "## 🎯 Objective & Experimental Scope",
                self.objective,
            ])

        lines.extend([
            "",
            "## 📊 Recorded Experimental Data & Measurements",
            "| Sample ID | Assay / Parameter | Value | Unit | Target | Dev (%) | QC Status | Notes |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :--- |",
        ])

        for r in self.records:
            tgt_str = f"{r.target_or_expected:g}" if r.target_or_expected is not None else "-"
            dev_str = f"{r.percent_deviation:+.1f}%" if r.percent_deviation is not None else "-"
            status_badge = f"**{r.status}**" if r.status != "PASS" else "PASS"
            lines.append(
                f"| `{r.sample_id}` | {r.parameter} | **{r.value:g}** | {r.unit} | {tgt_str} | {dev_str} | {status_badge} | {r.notes} |"
            )

        # Statistical Summary Table (for parameters with replicates)
        stats = self.calculate_statistics()
        reps = [s for s in stats if s.count > 1]
        if reps:
            lines.extend([
                "",
                "## 📈 Replicate Statistics (Mean, SD, %CV)",
                "| Sample ID | Parameter | N | Mean ± SD | %CV | Range [Min, Max] |",
                "| :--- | :--- | :---: | :--- | :---: | :--- |",
            ])
            for s in reps:
                lines.append(
                    f"| `{s.sample_id}` | {s.parameter} | {s.count} | **{s.mean:g} ± {s.std_dev:g}** {s.unit} | {s.cv_percent:.1f}% | [{s.min_value:g}, {s.max_value:g}] |"
                )

        if self.tubes:
            lines.extend([
                "",
                "## 🧊 Logged Tubes & Reagents",
                "| Tube ID | Sample Name | Type | Cycle | Freezer / Box / Slot | Owner / Maker | Communal | Volume | Concentration | Composition | Custom Fields |",
                "| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- | :--- |",
            ])
            for t in self.tubes:
                loc = " / ".join(p for p in (t.freezer_location, t.box_label, t.slot) if p) or "-"
                vol_s = f"{t.volume_ul:g} {t.volume_unit}" if t.volume_ul is not None else "-"
                conc_s = (
                    f"{t.concentration_value:g} {t.concentration_unit or ''}".strip()
                    if t.concentration_value is not None
                    else "-"
                )
                cf_s = ", ".join(f"{k}={v}" for k, v in t.custom_fields) or "-"
                own_s = t.owner_id or t.maker_id or "-"
                if t.owner_status:
                    own_s = f"{own_s} [{t.owner_status}]"
                comm_s = "Yes" if t.is_communal else "No"
                lines.append(
                    f"| `{t.tube_id}` | {t.sample_name} | {t.sample_type or '-'} | {t.cycle_number or '-'} | "
                    f"{loc} | {own_s} | {comm_s} | {vol_s} | {conc_s} | {t.composition_summary or '-'} | {cf_s} |"
                )

        if self.conclusions:
            lines.extend([
                "",
                "## 📝 Key Conclusions & Observations",
            ])
            for idx, c in enumerate(self.conclusions, 1):
                lines.append(f"{idx}. {c}")

        lines.append("")
        md_text = "\n".join(lines)

        if filepath:
            dir_name = os.path.dirname(os.path.abspath(filepath))
            if dir_name and not os.path.exists(dir_name):
                os.makedirs(dir_name, exist_ok=True)
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(md_text)

        return md_text

    def to_html(self, filepath: Optional[str] = None) -> str:
        """Export the lab report to a clean, printable HTML document."""
        import html

        def esc(val: Any) -> str:
            return html.escape(str(val) if val is not None else "")

        rows_html = []
        for r in self.records:
            tgt_str = f"{r.target_or_expected:g}" if r.target_or_expected is not None else "-"
            dev_str = f"{r.percent_deviation:+.1f}%" if r.percent_deviation is not None else "-"
            status_color = "#16A34A" if r.status == "PASS" else ("#CA8A04" if r.status == "FLAG" else "#DC2626")
            rows_html.append(
                f"<tr>"
                f"<td><code>{esc(r.sample_id)}</code></td>"
                f"<td>{esc(r.parameter)}</td>"
                f"<td><strong>{r.value:g}</strong></td>"
                f"<td>{esc(r.unit)}</td>"
                f"<td>{esc(tgt_str)}</td>"
                f"<td>{esc(dev_str)}</td>"
                f"<td style='color: {status_color}; font-weight: bold;'>{esc(r.status)}</td>"
                f"<td>{esc(r.notes)}</td>"
                f"</tr>"
            )

        stats = self.calculate_statistics()
        reps = [s for s in stats if s.count > 1]
        reps_html = ""
        if reps:
            rep_rows = []
            for s in reps:
                rep_rows.append(
                    f"<tr>"
                    f"<td><code>{esc(s.sample_id)}</code></td>"
                    f"<td>{esc(s.parameter)}</td>"
                    f"<td>{s.count}</td>"
                    f"<td><strong>{s.mean:g} ± {s.std_dev:g}</strong> {esc(s.unit)}</td>"
                    f"<td>{s.cv_percent:.1f}%</td>"
                    f"<td>[{s.min_value:g}, {s.max_value:g}]</td>"
                    f"</tr>"
                )
            reps_html = f"""
            <h2 style="font-size: 16px; color: #1E293B; margin-top: 24px;">📈 Replicate Statistics (Mean, SD, %CV)</h2>
            <table>
                <thead>
                    <tr><th>Sample ID</th><th>Parameter</th><th>N</th><th>Mean ± SD</th><th>%CV</th><th>Range [Min, Max]</th></tr>
                </thead>
                <tbody>{''.join(rep_rows)}</tbody>
            </table>
            """

        tubes_html = ""
        if self.tubes:
            t_rows = []
            for t in self.tubes:
                loc = " / ".join(p for p in (t.freezer_location, t.box_label, t.slot) if p) or "-"
                vol_s = f"{t.volume_ul:g} {t.volume_unit}" if t.volume_ul is not None else "-"
                conc_s = (
                    f"{t.concentration_value:g} {t.concentration_unit or ''}".strip()
                    if t.concentration_value is not None
                    else "-"
                )
                cf_s = ", ".join(f"{k}={v}" for k, v in t.custom_fields) or "-"
                t_rows.append(
                    f"<tr>"
                    f"<td><code>{esc(t.tube_id)}</code></td>"
                    f"<td>{esc(t.sample_name)}</td>"
                    f"<td>{esc(t.sample_type or '-')}</td>"
                    f"<td>{esc(t.cycle_number or '-')}</td>"
                    f"<td>{esc(loc)}</td>"
                    f"<td>{esc(vol_s)}</td>"
                    f"<td>{esc(conc_s)}</td>"
                    f"<td>{esc(t.composition_summary or '-')}</td>"
                    f"<td>{esc(cf_s)}</td>"
                    f"</tr>"
                )
            tubes_html = f"""
            <h2 style="font-size: 16px; color: #1E293B; margin-top: 24px;">🧊 Logged Tubes & Reagents</h2>
            <table>
                <thead>
                    <tr><th>Tube ID</th><th>Sample Name</th><th>Type</th><th>Cycle</th><th>Location</th><th>Volume</th><th>Concentration</th><th>Composition</th><th>Custom Fields</th></tr>
                </thead>
                <tbody>{''.join(t_rows)}</tbody>
            </table>
            """

        conclusions_html = ""
        if self.conclusions:
            c_items = "".join(f"<li>{esc(c)}</li>" for c in self.conclusions)
            conclusions_html = f"""
            <h2 style="font-size: 16px; color: #1E293B; margin-top: 24px;">📝 Key Conclusions & Observations</h2>
            <ul style="line-height: 1.6; color: #334155;">{c_items}</ul>
            """

        html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{esc(self.title)}</title>
<style>
  :root {{
    --bg: #F8FAFC;
    --surface: #FFFFFF;
    --ink: #0F172A;
    --ink-muted: #64748B;
    --hairline: #E2E8F0;
    --accent: #1D4ED8;
  }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    color: var(--ink);
    background: var(--bg);
    margin: 0;
    padding: 24px;
  }}
  .container {{
    max-width: 900px;
    margin: 0 auto;
    background: var(--surface);
    border: 1px solid var(--hairline);
    border-radius: 8px;
    box-shadow: 0 1px 3px rgba(0,0,0,0.06);
    padding: 32px;
  }}
  .header {{
    border-bottom: 2px solid var(--hairline);
    padding-bottom: 16px;
    margin-bottom: 24px;
  }}
  h1 {{ margin: 0 0 8px 0; font-size: 24px; color: var(--ink); }}
  .meta-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 12px;
    font-size: 13px;
    color: var(--ink-muted);
    margin-bottom: 16px;
  }}
  .meta-item strong {{ color: var(--ink); }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
    margin-top: 12px;
  }}
  th, td {{
    text-align: left;
    padding: 8px 10px;
    border-bottom: 1px solid var(--hairline);
  }}
  th {{
    background: var(--bg);
    color: var(--ink-muted);
    font-weight: 600;
  }}
  code {{
    background: var(--bg);
    padding: 2px 4px;
    border: 1px solid var(--hairline);
    border-radius: 4px;
    font-size: 12px;
  }}
  .btn-print {{
    background: var(--accent);
    color: #FFFFFF;
    border: none;
    border-radius: 6px;
    padding: 8px 16px;
    font-size: 14px;
    font-weight: 500;
    cursor: pointer;
    margin-bottom: 20px;
  }}
  .btn-print:hover {{ opacity: 0.9; }}
  @media print {{
    .no-print, button {{ display: none !important; }}
    body, .container {{
      background: #FFFFFF !important;
      color: #000000 !important;
      margin: 0;
      padding: 0;
      box-shadow: none !important;
      max-width: 100% !important;
    }}
    table {{ page-break-inside: auto; }}
    tr {{ page-break-inside: avoid; page-break-after: auto; }}
  }}
</style>
</head>
<body>
<div class="container">
  <div class="no-print" style="text-align: right;">
    <button class="btn-print" onclick="window.print()">🖨️ Print / Save PDF</button>
  </div>
  <div class="header">
    <h1>🔬 {esc(self.title)}</h1>
    <div class="meta-grid">
      <div class="meta-item"><strong>Date:</strong> {esc(self.date)}</div>
      <div class="meta-item"><strong>Experimenter:</strong> {esc(self.experimenter)}{f" ({esc(self.owner_status)})" if self.owner_status else ""}</div>
      <div class="meta-item"><strong>Project:</strong> {esc(self.project)}</div>
    </div>
    {f"<p style='color: #475569; font-size: 14px; margin: 8px 0 0 0;'><strong>Objective:</strong> {esc(self.objective)}</p>" if self.objective else ""}
  </div>

  <h2 style="font-size: 16px; color: #1E293B;">📊 Experimental Data & Measurements</h2>
  <table>
    <thead>
      <tr>
        <th>Sample ID</th><th>Parameter</th><th>Value</th><th>Unit</th><th>Target</th><th>Deviation</th><th>QC</th><th>Notes</th>
      </tr>
    </thead>
    <tbody>
      {''.join(rows_html)}
    </tbody>
  </table>

  {reps_html}
  {tubes_html}
  {conclusions_html}
</div>
</body>
</html>
"""
        if filepath:
            dir_name = os.path.dirname(os.path.abspath(filepath))
            if dir_name and not os.path.exists(dir_name):
                os.makedirs(dir_name, exist_ok=True)
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(html_content)

        return html_content

    def to_excel(self, filepath: str) -> str:
        """Export the lab report to a styled Microsoft Excel workbook with formulas and QC formatting."""
        try:
            import openpyxl
        except ImportError:
            raise ImportError(
                "Exporting lab reports to Excel requires 'openpyxl'. "
                "Install it with: pip install 'biolabcalc[excel]'"
            )

        wb = openpyxl.Workbook()
        try:
            self._build_excel_content(wb)
            dir_name = os.path.dirname(os.path.abspath(filepath))
            if dir_name and not os.path.exists(dir_name):
                os.makedirs(dir_name, exist_ok=True)
            wb.save(filepath)
            return filepath
        finally:
            wb.close()

    def _build_excel_content(self, wb: Any) -> None:
        """Populate workbook with report sections and styling."""
        try:
            from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
        except ImportError:
            raise ImportError(
                "Exporting lab reports to Excel requires 'openpyxl'. "
                "Install it with: pip install 'biolabcalc[excel]'"
            )

        ws = wb.active
        ws.title = "Lab_Report"
        ws.views.sheetView[0].showGridLines = True
        _configure_print_setup(ws, orientation="landscape", fit_to_width=1, fit_to_height=0)

        # Styles
        navy_header = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
        teal_sub = PatternFill(start_color="008080", end_color="008080", fill_type="solid")
        light_gray = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
        pass_fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")  # soft green
        flag_fill = PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid")  # soft yellow
        fail_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")  # soft red

        white_bold = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        title_font = Font(name="Calibri", size=16, bold=True, color="1F497D")
        sub_font = Font(name="Calibri", size=10, italic=True, color="595959")
        bold_font = Font(name="Calibri", size=11, bold=True)
        regular_font = Font(name="Calibri", size=11)

        thin_border = Border(
            left=Side(style="thin", color="D9D9D9"),
            right=Side(style="thin", color="D9D9D9"),
            top=Side(style="thin", color="D9D9D9"),
            bottom=Side(style="thin", color="D9D9D9"),
        )

        # 1. Header Banner
        ws.merge_cells("A1:H1")
        ws["A1"] = f"🔬 {self.title}"
        ws["A1"].font = title_font
        ws["A1"].alignment = Alignment(vertical="center")

        ws.merge_cells("A2:H2")
        ws["A2"] = f"Researcher: {self.experimenter}   |   Project: {self.project}   |   Date: {self.date}"
        ws["A2"].font = sub_font

        if self.objective:
            ws.merge_cells("A3:H3")
            ws["A3"] = f"Objective: {self.objective}"
            ws["A3"].font = regular_font
            start_row = 5
        else:
            start_row = 4

        # 2. Data Table
        headers = ["Sample ID", "Parameter / Assay", "Measured Value", "Unit", "Target Value", "Deviation (%)", "QC Status", "Bench Notes"]
        for col_idx, h in enumerate(headers, 1):
            cell = ws.cell(row=start_row, column=col_idx, value=h)
            cell.fill = navy_header
            cell.font = white_bold
            cell.alignment = Alignment(horizontal="center", vertical="center")

        curr_row = start_row + 1
        for r in self.records:
            c1 = ws.cell(row=curr_row, column=1, value=r.sample_id)
            c2 = ws.cell(row=curr_row, column=2, value=r.parameter)
            c3 = ws.cell(row=curr_row, column=3, value=r.value)
            c4 = ws.cell(row=curr_row, column=4, value=r.unit)
            c5 = ws.cell(row=curr_row, column=5, value=r.target_or_expected if r.target_or_expected is not None else "")
            
            # Excel formula for deviation: =IF(E{row}<>"", (C{row}-E{row})/E{row}, "")
            c6 = ws.cell(row=curr_row, column=6)
            if r.target_or_expected is not None:
                c6.value = f"=(C{curr_row}-E{curr_row})/E{curr_row}"
                c6.number_format = "+0.0%;-0.0%;0.0%"
            else:
                c6.value = ""

            c7 = ws.cell(row=curr_row, column=7, value=r.status)
            c8 = ws.cell(row=curr_row, column=8, value=r.notes)

            # Alignment and fonts
            for col in range(1, 9):
                cell = ws.cell(row=curr_row, column=col)
                cell.font = regular_font
                cell.border = thin_border
                if col in (3, 5):
                    cell.alignment = Alignment(horizontal="right")
                elif col in (1, 4, 6, 7):
                    cell.alignment = Alignment(horizontal="center")

            # QC Status coloring
            if r.status == "PASS":
                c7.fill = pass_fill
            elif r.status == "FLAG":
                c7.fill = flag_fill
            elif r.status == "FAIL":
                c7.fill = fail_fill

            curr_row += 1

        # 3. Statistics Table
        curr_row += 2
        ws.cell(row=curr_row, column=1, value="📈 SUMMARY REPLICATE STATISTICS").font = Font(name="Calibri", size=13, bold=True, color="008080")
        curr_row += 1

        stat_headers = ["Sample ID", "Parameter", "Unit", "N", "Mean", "Std Dev", "%CV", "Min", "Max"]
        for col_idx, sh in enumerate(stat_headers, 1):
            cell = ws.cell(row=curr_row, column=col_idx, value=sh)
            cell.fill = teal_sub
            cell.font = white_bold
            cell.alignment = Alignment(horizontal="center")

        curr_row += 1
        stats = self.calculate_statistics()
        for s in stats:
            ws.cell(row=curr_row, column=1, value=s.sample_id).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=2, value=s.parameter)
            ws.cell(row=curr_row, column=3, value=s.unit).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=4, value=s.count).alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=5, value=s.mean)
            ws.cell(row=curr_row, column=6, value=s.std_dev)
            c_cv = ws.cell(row=curr_row, column=7, value=s.cv_percent / 100.0)
            c_cv.number_format = "0.0%"
            c_cv.alignment = Alignment(horizontal="center")
            ws.cell(row=curr_row, column=8, value=s.min_value)
            ws.cell(row=curr_row, column=9, value=s.max_value)

            for col in range(1, 10):
                cell = ws.cell(row=curr_row, column=col)
                cell.font = regular_font
                cell.border = thin_border
            curr_row += 1

        # 4. Conclusions Block
        if self.conclusions:
            curr_row += 2
            ws.cell(row=curr_row, column=1, value="📝 KEY CONCLUSIONS & OBSERVATIONS").font = Font(name="Calibri", size=13, bold=True, color="1F497D")
            curr_row += 1
            for c in self.conclusions:
                ws.cell(row=curr_row, column=1, value=f"• {c}").font = regular_font
                curr_row += 1

        # Auto-adjust column widths
        for col in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col[0].column)
            for cell in col:
                val = str(cell.value or "")
                if not cell.coordinate in ws.merged_cells:
                    max_len = max(max_len, len(val))
            ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 50)

        # 5. Tube & Reagent Inventory Sheet
        if self.tubes:
            ws_tubes = wb.create_sheet(title="Tube_Inventory")
            ws_tubes.views.sheetView[0].showGridLines = True
            _configure_print_setup(ws_tubes, orientation="landscape", fit_to_width=1, fit_to_height=0)
            ws_tubes["A1"] = f"🧊 {self.title} — Tube & Reagent Inventory"
            ws_tubes["A1"].font = title_font
            t_headers = [
                "Tube ID", "Sample Name", "Alt Names", "Type", "Cycle #",
                "Freezer", "Box Label", "Box Color", "Slot", "Owner / Maker", "Owner Status", "Communal?", "Volume (uL)",
                "Vol Unit", "Conc", "Conc Unit", "MW (Da)", "pH",
                "Prep Scale", "Ref #", "Composition", "Sequence", "Custom Fields", "Notes",
            ]
            for c_idx, h in enumerate(t_headers, 1):
                c = ws_tubes.cell(row=3, column=c_idx, value=h)
                c.fill = navy_header
                c.font = white_bold
                c.alignment = Alignment(horizontal="center", vertical="center")
            for r_idx, t in enumerate(self.tubes, 4):
                cf_str = json.dumps({k: v for k, v in t.custom_fields}) if t.custom_fields else ""
                row_vals = [
                    t.tube_id,
                    t.sample_name,
                    " | ".join(t.alt_names),
                    t.sample_type or "",
                    t.cycle_number or "",
                    t.freezer_location or "",
                    t.box_label or "",
                    t.box_color or "",
                    t.slot or "",
                    t.owner_id or t.maker_id or "",
                    t.owner_status or "",
                    "Yes" if t.is_communal else "No",
                    t.volume_ul,
                    t.volume_unit,
                    t.concentration_value,
                    t.concentration_unit or "",
                    t.mw_da,
                    t.ph,
                    t.prep_scale or "",
                    t.reference_number or "",
                    t.composition_summary or "",
                    t.sequence or "",
                    cf_str,
                    t.notes or "",
                ]
                for c_idx, val in enumerate(row_vals, 1):
                    cell = ws_tubes.cell(row=r_idx, column=c_idx)
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        cell.value = val
                    else:
                        cell.value = "" if val is None else str(val)
                        if cell.value:
                            cell.data_type = "s"
                    cell.font = regular_font
                    cell.border = thin_border
            for col in ws_tubes.columns:
                max_len = 0
                col_letter = get_column_letter(col[0].column)
                for cell in col:
                    val = str(cell.value or "")
                    max_len = max(max_len, len(val))
                ws_tubes.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 45)

    def to_csv(self, filepath: str) -> str:
        """Export raw measurement records to CSV."""
        dir_name = os.path.dirname(os.path.abspath(filepath))
        if dir_name and not os.path.exists(dir_name):
            os.makedirs(dir_name, exist_ok=True)
        with open(filepath, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["Sample_ID", "Parameter", "Value", "Unit", "Target", "Deviation_Percent", "QC_Status", "Timestamp", "Notes"])
            for r in self.records:
                writer.writerow([
                    r.sample_id,
                    r.parameter,
                    r.value,
                    r.unit,
                    r.target_or_expected if r.target_or_expected is not None else "",
                    r.percent_deviation if r.percent_deviation is not None else "",
                    r.status,
                    r.timestamp,
                    r.notes,
                ])
        return filepath

    def to_json(self, filepath: Optional[str] = None) -> str:
        """Export report and records to JSON string or file."""
        data = {
            "title": self.title,
            "experimenter": self.experimenter,
            "owner": {
                "owner_id": self.owner_id,
                "owner_name": self.owner_name,
                "owner_initials": self.owner_initials,
                "owner_role": self.owner_role,
                "owner_status": self.owner_status,
            },
            "project": self.project,
            "date": self.date,
            "objective": self.objective,
            "records": [asdict(r) for r in self.records],
            "tubes": [asdict(t) for t in self.tubes],
            "statistics": [asdict(s) for s in self.calculate_statistics()],
            "conclusions": self.conclusions,
        }
        json_str = json.dumps(data, indent=2)
        if filepath:
            dir_name = os.path.dirname(os.path.abspath(filepath))
            if dir_name and not os.path.exists(dir_name):
                os.makedirs(dir_name, exist_ok=True)
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(json_str)
        return json_str

    export_markdown = to_markdown
    export_json = to_json
    export_csv = to_csv
    export_excel = to_excel


    @classmethod
    def from_json(cls, json_str_or_path: str) -> LabReport:
        """Load a LabReport and its records from a JSON string or file path."""
        data: Dict[str, Any]
        if "\n" not in json_str_or_path and "\r" not in json_str_or_path and len(json_str_or_path) < 260:
            try:
                if os.path.exists(json_str_or_path):
                    with open(json_str_or_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                else:
                    data = json.loads(json_str_or_path)
            except OSError:
                data = json.loads(json_str_or_path)
        else:
            data = json.loads(json_str_or_path)

        rep = cls(
            title=data.get("title", "Laboratory Experiment Report"),
            experimenter=data.get("experimenter", "Researcher"),
            project=data.get("project", "General"),
            objective=data.get("objective", ""),
            date=data.get("date"),
        )
        for r in data.get("records", []):
            rep.records.append(MeasurementRecord(
                sample_id=r.get("sample_id", "Sample-1"),
                parameter=r.get("parameter", "Measurement"),
                value=float(r.get("value", 0.0)),
                unit=r.get("unit", ""),
                target_or_expected=r.get("target_or_expected"),
                tolerance_pct=r.get("tolerance_pct"),
                status=r.get("status", "PASS"),
                timestamp=r.get("timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                notes=r.get("notes", ""),
            ))
        for t in data.get("tubes", []):
            rep.tubes.append(TubeLogRecord(
                tube_id=t.get("tube_id", f"T-{len(rep.tubes) + 1}"),
                sample_name=t.get("sample_name", "Sample"),
                sample_type=t.get("sample_type"),
                alt_names=tuple(t.get("alt_names") or ()),
                cycle_number=t.get("cycle_number"),
                sequence=t.get("sequence"),
                composition_summary=t.get("composition_summary"),
                box_label=t.get("box_label"),
                box_color=t.get("box_color"),
                freezer_location=t.get("freezer_location"),
                slot=t.get("slot"),
                volume_ul=t.get("volume_ul"),
                volume_unit=t.get("volume_unit", "uL"),
                concentration_value=t.get("concentration_value"),
                concentration_unit=t.get("concentration_unit"),
                mw_da=t.get("mw_da"),
                ph=t.get("ph"),
                prep_scale=t.get("prep_scale"),
                reference_number=t.get("reference_number"),
                custom_fields=tuple((k, v) for k, v in (t.get("custom_fields") or ())),
                notes=t.get("notes", ""),
                timestamp=t.get("timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            ))
        rep.conclusions = list(data.get("conclusions", []))
        return rep

    @classmethod
    def from_csv(cls, filepath_or_str: str) -> LabReport:
        """Load a LabReport and its records from a CSV file or string."""
        rep = cls()
        reader = None
        if "\n" not in filepath_or_str and "\r" not in filepath_or_str and len(filepath_or_str) < 260:
            try:
                if os.path.exists(filepath_or_str):
                    with open(filepath_or_str, "r", encoding="utf-8") as f:
                        reader = list(csv.DictReader(f))
            except OSError:
                pass
        if reader is None:
            import io
            reader = list(csv.DictReader(io.StringIO(filepath_or_str)))

        for row in reader:
            val = float(row.get("Value", 0.0))
            tgt_raw = row.get("Target / Expected")
            tgt = float(tgt_raw) if tgt_raw and tgt_raw != "-" else None
            tol_raw = row.get("Tolerance (%)")
            tol = float(tol_raw) if tol_raw and tol_raw != "-" else None
            rep.records.append(MeasurementRecord(
                sample_id=row.get("Sample ID", "Sample-1"),
                parameter=row.get("Parameter", "Measurement"),
                value=val,
                unit=row.get("Unit", ""),
                target_or_expected=tgt,
                tolerance_pct=tol,
                status=row.get("Status", "PASS"),
                timestamp=row.get("Timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                notes=row.get("Notes", ""),
            ))
        return rep

    @classmethod
    def from_markdown(cls, filepath_or_str: str) -> LabReport:
        """Load a LabReport and its records from a Markdown report file or string."""
        content: str
        if "\n" not in filepath_or_str and "\r" not in filepath_or_str and len(filepath_or_str) < 260:
            try:
                if os.path.exists(filepath_or_str):
                    with open(filepath_or_str, "r", encoding="utf-8") as f:
                        content = f.read()
                else:
                    content = filepath_or_str
            except OSError:
                content = filepath_or_str
        else:
            content = filepath_or_str

        rep = cls()
        in_table = False
        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("# 🧪 "):
                rep.title = line[4:].strip()
            elif line.startswith("| Sample ID |"):
                in_table = True
                continue
            elif in_table and line.startswith("| :---"):
                continue
            elif in_table and line.startswith("|"):
                parts = [p.strip() for p in line.split("|")[1:-1]]
                if len(parts) >= 8:
                    s_id = parts[0].strip("`")
                    param = parts[1]
                    val_str = parts[2].replace("*", "").strip()
                    try:
                        val = float(val_str)
                    except ValueError:
                        continue
                    unit = parts[3]
                    tgt_str = parts[4]
                    tgt = float(tgt_str) if tgt_str and tgt_str != "-" else None
                    status = parts[6]
                    notes = parts[7]
                    rep.records.append(MeasurementRecord(
                        sample_id=s_id,
                        parameter=param,
                        value=val,
                        unit=unit,
                        target_or_expected=tgt,
                        status=status,
                        notes=notes,
                    ))
            elif in_table and not line.startswith("|"):
                in_table = False
        return rep

    @classmethod
    def load_or_create(cls, filepath: str, title: str = "Laboratory Experiment Report") -> LabReport:
        """Load an existing report from file if present, or create a new empty report session."""
        if os.path.exists(filepath):
            ext = os.path.splitext(filepath)[1].lower()
            if ext == ".json":
                try:
                    return cls.from_json(filepath)
                except Exception:
                    pass
            elif ext in (".md", ".markdown", ".txt"):
                try:
                    rep = cls.from_markdown(filepath)
                    if rep.records:
                        return rep
                except Exception:
                    pass
            elif ext == ".csv":
                try:
                    rep = cls.from_csv(filepath)
                    if rep.records:
                        return rep
                except Exception:
                    pass
        return cls(title=title)


# Global default active session for easy interactive / script recording
_DEFAULT_REPORT: LabReport = LabReport()


def get_active_report() -> LabReport:
    """Return the global default active LabReport session."""
    return _DEFAULT_REPORT


def new_lab_report(
    title: str = "Laboratory Experiment Report",
    experimenter: str = "Researcher",
    project: str = "General",
    objective: str = "",
) -> LabReport:
    """Initialize a fresh active LabReport session."""
    global _DEFAULT_REPORT
    _DEFAULT_REPORT = LabReport(
        title=title,
        experimenter=experimenter,
        project=project,
        objective=objective,
    )
    return _DEFAULT_REPORT


def record_measurement(
    sample_id: str,
    parameter: str,
    value: float,
    unit: str,
    target: Optional[float] = None,
    tolerance_pct: Optional[float] = None,
    notes: str = "",
) -> MeasurementRecord:
    """Quick one-line function to record a measurement into the active lab report."""
    return _DEFAULT_REPORT.add_record(
        sample_id=sample_id,
        parameter=parameter,
        value=value,
        unit=unit,
        target=target,
        tolerance_pct=tolerance_pct,
        notes=notes,
    )


def auto_record(
    result: Any,
    report: Optional[LabReport] = None,
    sample_id: str = "Sample-1",
    notes: str = "",
) -> List[MeasurementRecord]:
    """Automatically map quantitative parameters from any BioLabCalc calculation result into a LabReport.

    Extracts primary analytical variables across molecular biology calculators (PCR, IVT, Digestion,
    Ligation, Gibson, NanoDrop, Protein Quantification, Buffers, E. coli Growth, and Precipitation)
    and records them as structured MeasurementRecords in the specified report (or active default report).

    Args:
        result: A calculation result dataclass, object, or dict.
        report: Target LabReport instance (defaults to active global report).
        sample_id: Identifier for the sample/aliquot (defaults to 'Sample-1').
        notes: Optional contextual notes to append to each measurement record.

    Returns:
        List of created MeasurementRecord instances.
    """
    rep = report if report is not None else get_active_report()
    created: List[MeasurementRecord] = []

    def _rec(param: str, val: Any, unit: str, target: Optional[float] = None, tol: Optional[float] = None):
        try:
            v_float = float(val)
        except (TypeError, ValueError):
            return
        rec = rep.add_record(
            sample_id=sample_id,
            parameter=param,
            value=v_float,
            unit=unit,
            target=target,
            tolerance_pct=tol,
            notes=notes,
        )
        created.append(rec)

    type_name = type(result).__name__

    # 1. PCR Kinetics & Optimization
    if hasattr(result, "amplicon_length_bp") and hasattr(result, "amplicon_yield_ng"):
        _rec("Amplicon Length", getattr(result, "amplicon_length_bp", 0), "bp")
        _rec("Template Input", getattr(result, "template_initial_ng", 0), "ng")
        _rec("Amplicon Yield", getattr(result, "amplicon_yield_ng", 0), "ng")
        _rec("Amplicon pmol", getattr(result, "amplicon_yield_pmol", 0), "pmol")
        _rec("PCR Efficiency", getattr(result, "efficiency_percent", 0), "%", target=100.0, tol=20.0)
        _rec("dNTP Initial", getattr(result, "dntp_initial_nmol", 0), "nmol")
        _rec("dNTP Consumed", getattr(result, "dntp_consumed_nmol", 0), "nmol")
    elif hasattr(result, "annealing_temp_celsius") and hasattr(result, "extension_time_seconds"):
        _rec("Annealing Temp", getattr(result, "annealing_temp_celsius", 0), "°C")
        _rec("Extension Time", getattr(result, "extension_time_seconds", 0), "s")
        _rec("GC Content", getattr(result, "gc_percent", 0), "%")

    # 2. In Vitro Transcription (IVT)
    elif hasattr(result, "rna_yield_ug") and hasattr(result, "transcript_turnover_ratio"):
        _rec("RNA Length", getattr(result, "rna_length", 0), "nt")
        _rec("RNA Molecular Weight", getattr(result, "rna_mw", 0), "Da")
        _rec("RNA Yield", getattr(result, "rna_yield_ug", 0), "µg")
        _rec("RNA Yield pmol", getattr(result, "rna_yield_pmol", 0), "pmol")
        _rec("Turnover Ratio", getattr(result, "transcript_turnover_ratio", 0), "x")
        _rec("NTP Incorporation", getattr(result, "ntp_incorporation_percent", 0), "%", target=100.0, tol=30.0)
        _rec("Overall Efficiency", getattr(result, "overall_efficiency_percent", 0), "%")
        _rec("Pyrophosphate Released", getattr(result, "pyrophosphate_released_ug", 0), "µg")
    elif hasattr(result, "optimal_incubation_hours"):
        _rec("Optimal Incubation Time", getattr(result, "optimal_incubation_hours", 0), "h")

    # 3. Restriction Digestion
    elif hasattr(result, "dna_mass_ug") and hasattr(result, "reaction_volume_ul") and hasattr(result, "enzyme_1"):
        _rec("DNA Mass", getattr(result, "dna_mass_ug", 0), "µg")
        _rec("Reaction Volume", getattr(result, "reaction_volume_ul", 0), "µL")
        _rec("Incubation Temp", getattr(result, "incubation_temp_celsius", 0), "°C")
        _rec("Incubation Time", getattr(result, "incubation_time_min", 0), "min")

    # 4. Molecular Assembly (Ligation, Gibson, Golden Gate)
    elif hasattr(result, "vector_mass_ng") and hasattr(result, "insert_mass_ng"):
        _rec("Vector Mass", getattr(result, "vector_mass_ng", 0), "ng")
        _rec("Insert Mass", getattr(result, "insert_mass_ng", 0), "ng")
        _rec("Molar Ratio", getattr(result, "molar_ratio_insert_to_vector", 0), "ratio")
        _rec("Vector pmol", getattr(result, "vector_pmol", 0), "pmol")
        _rec("Insert pmol", getattr(result, "insert_pmol", 0), "pmol")
    elif hasattr(result, "vector_mass_ng") and hasattr(result, "total_dna_pmol"):
        _rec("Vector Mass", getattr(result, "vector_mass_ng", 0), "ng")
        _rec("Total DNA pmol", getattr(result, "total_dna_pmol", 0), "pmol")
        for i, mass in enumerate(getattr(result, "insert_masses_ng", [])):
            _rec(f"Insert {i + 1} Mass", mass, "ng")
    elif hasattr(result, "total_dna_mass_ng") and hasattr(result, "insert_to_vector_ratio"):
        _rec("Vector Mass", getattr(result, "vector_mass_ng", 0), "ng")
        _rec("Total DNA Mass", getattr(result, "total_dna_mass_ng", 0), "ng")
        _rec("Molar Ratio", getattr(result, "insert_to_vector_ratio", 0), "ratio")

    # 5. Protein Quantification & Yield
    elif hasattr(result, "concentration_mg_ml") and hasattr(result, "total_yield_mg"):
        _rec("Protein Concentration", getattr(result, "concentration_mg_ml", 0), "mg/mL")
        _rec("Total Protein Yield", getattr(result, "total_yield_mg", 0), "mg")
        _rec("Molarity", getattr(result, "molarity_um", 0), "µM")
        _rec("Molecular Weight", getattr(result, "molecular_weight", 0), "Da")
    elif hasattr(result, "extinction_coeff_reduced") and hasattr(result, "molecular_weight"):
        _rec("Extinction Coeff (reduced)", getattr(result, "extinction_coeff_reduced", 0), "M⁻¹cm⁻¹")
        _rec("Molecular Weight", getattr(result, "molecular_weight", 0), "Da")

    # 6. Spectroscopy & NanoDrop QC
    elif hasattr(result, "a260") and hasattr(result, "a280") and hasattr(result, "a260_a280_ratio"):
        st = str(getattr(result, "sample_type", "dna")).lower()
        target_ratio = 2.0 if "rna" in st else 1.8
        _rec("A260", getattr(result, "a260", 0), "AU")
        _rec("A280", getattr(result, "a280", 0), "AU")
        _rec("A230", getattr(result, "a230", 0), "AU")
        _rec("A260/A280", getattr(result, "a260_a280_ratio", 0), "ratio", target=target_ratio, tol=15.0)
        _rec("A260/A230", getattr(result, "a260_a230_ratio", 0), "ratio", target=2.0, tol=20.0)
        _rec("Corrected Concentration", getattr(result, "corrected_concentration_ng_ul", 0), "ng/µL")
    elif hasattr(result, "target_molarity_um") and hasattr(result, "required_mass_ug"):
        _rec("Target Molarity", getattr(result, "target_molarity_um", 0), "µM")
        _rec("Required Mass", getattr(result, "required_mass_ug", 0), "µg")
        _rec("Actual Concentration", getattr(result, "actual_concentration_ng_ul", 0), "ng/µL")
        _rec("Expected A260", getattr(result, "expected_nanodrop_a260_sequence_specific", 0), "AU")

    # 7. Buffers & Reconstitution
    elif hasattr(result, "target_volume_ml") and (hasattr(result, "ph_specification") or hasattr(result, "components")):
        _rec("Buffer Volume", getattr(result, "target_volume_ml", 0), "mL")
    elif hasattr(result, "target_volume_ml") and hasattr(result, "hepes_salt_g"):
        _rec("Buffer Volume", getattr(result, "target_volume_ml", 0), "mL")

    # 8. Bacterial Growth & Induction
    elif hasattr(result, "doubling_time_min") and hasattr(result, "hours_to_target_od"):
        _rec("Doubling Time", getattr(result, "doubling_time_min", 0), "min")
        _rec("Time to Target OD", getattr(result, "hours_to_target_od", 0), "h")
        _rec("Target Cells/mL", getattr(result, "target_cells_per_ml", 0), "cells/mL")
    elif hasattr(result, "plasmid_yield_ug") and hasattr(result, "culture_volume_ml"):
        _rec("Plasmid Yield", getattr(result, "plasmid_yield_ug", 0), "µg")
        _rec("Culture Volume", getattr(result, "culture_volume_ml", 0), "mL")

    # 9. Nucleic Acid Precipitation
    elif hasattr(result, "sample_volume_ul") and hasattr(result, "alcohol_volume_ul"):
        _rec("Sample Volume", getattr(result, "sample_volume_ul", 0), "µL")
        _rec("Salt Volume", getattr(result, "salt_volume_ul", 0), "µL")
        _rec("Alcohol Volume", getattr(result, "alcohol_volume_ul", 0), "µL")

    # 10. Molecular Weight & Biopolymer Properties
    elif hasattr(result, "average_mw") and hasattr(result, "length"):
        _rec("Sequence Length", getattr(result, "length", 0), "nt")
        _rec("Average MW", getattr(result, "average_mw", 0), "Da")
        _rec("GC Content", getattr(result, "gc_content", 0), "%")

    # 11. Generic mapping for Dict or objects with numeric attributes
    elif isinstance(result, dict):
        for k, v in result.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                _rec(k.replace("_", " ").title(), v, "")

    return created

