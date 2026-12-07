"""NGS library preparation: molarity conversion, adapter ligation, SPRI cleanup, multiplexing."""

from __future__ import annotations

from dataclasses import dataclass
import html
import math
from typing import Any, List, Mapping, Optional, Sequence, Tuple, Union

from .dose_response import _validate_positive_scalar


@dataclass(frozen=True)
class LibraryMolarityResult:
    """Immutable dsDNA NGS library nanomolar quantification & dilution plan."""

    concentration_ng_ul: float
    avg_fragment_bp: float
    molarity_nm: float
    target_loading_nm: float
    target_pool_volume_ul: float
    library_volume_ul: float
    diluent_volume_ul: float
    feasible: bool
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>NGS Library Molarity</h4>"
            f"<p><strong>Concentration:</strong> {html.escape(f'{self.molarity_nm:.2f}')} nM "
            f"({html.escape(f'{self.avg_fragment_bp:.0f}')} bp) | "
            f"<strong>Spike-in ({self.target_loading_nm:g} nM):</strong> {html.escape(f'{self.library_volume_ul:.2f}')} &mu;L</p>"
            "</div>"
        )


@dataclass(frozen=True)
class AdapterLigationResult:
    """Immutable NGS Y-adapter / hairpin adapter molar stoichiometry."""

    dna_mass_ng: float
    avg_insert_bp: float
    insert_pmol: float
    molar_ratio: float
    adapter_pmol_required: float
    adapter_stock_um: float
    adapter_volume_ul: float

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>NGS Adapter Ligation</h4>"
            f"<p><strong>Insert:</strong> {html.escape(f'{self.insert_pmol:.3f}')} pmol | "
            f"<strong>Adapter ({self.molar_ratio:g}:1):</strong> {html.escape(f'{self.adapter_volume_ul:.2f}')} &mu;L</p>"
            "</div>"
        )


@dataclass(frozen=True)
class SPRICleanupResult:
    """Immutable SPRI bead cleanup / double-sided size-selection recipe."""

    sample_volume_ul: float
    mode: str
    ratio_first: float
    ratio_second: Optional[float]
    first_bead_ul: float
    second_bead_ul: Optional[float]
    elution_volume_ul: float
    expected_size_desc: str

    def _repr_html_(self) -> str:
        second_txt = "N/A" if self.second_bead_ul is None else f"{self.second_bead_ul:.1f} uL"
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>SPRI Cleanup ({html.escape(self.mode)})</h4>"
            f"<p><strong>Beads 1st:</strong> {html.escape(f'{self.first_bead_ul:.1f}')} &mu;L | "
            f"<strong>Beads 2nd:</strong> {html.escape(second_txt)} | "
            f"<strong>Target:</strong> {html.escape(self.expected_size_desc)}</p>"
            "</div>"
        )


@dataclass(frozen=True)
class MultiplexCollision:
    """Immutable pair of sample barcodes failing minimum Hamming separation."""

    sample_a: str
    sample_b: str
    index_type: str
    index_a: str
    index_b: str
    hamming_distance: int


@dataclass(frozen=True)
class MultiplexLibraryEntry:
    """Normalized pooled library volume allocation."""

    name: str
    molarity_nm: float
    i7_index: str
    i5_index: str
    weight: float
    library_volume_ul: float


@dataclass(frozen=True)
class MultiplexPoolResult:
    """Immutable equimolar or weighted NGS multiplexing plan with index collision & 2-channel checks."""

    entries: Tuple[MultiplexLibraryEntry, ...]
    diluent_volume_ul: float
    total_pool_volume_ul: float
    target_pool_nm: float
    chemistry: str
    collisions: Tuple[MultiplexCollision, ...]
    dark_cycle_positions: Tuple[int, ...]
    warnings: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "entries", tuple(self.entries))
        object.__setattr__(self, "collisions", tuple(self.collisions))
        object.__setattr__(self, "dark_cycle_positions", tuple(int(p) for p in self.dark_cycle_positions))
        object.__setattr__(self, "warnings", tuple(str(w) for w in self.warnings))

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>NGS Multiplex Pool</h4>"
            f"<p><strong>Libraries:</strong> {len(self.entries)} | "
            f"<strong>Collisions:</strong> {len(self.collisions)} | "
            f"<strong>Dark-Cycle Positions:</strong> {len(self.dark_cycle_positions)}</p>"
            "</div>"
        )


def calculate_library_molarity(
    concentration_ng_ul: float,
    avg_fragment_bp: float,
    target_loading_nm: float = 4.0,
    target_pool_volume_ul: float = 20.0,
) -> LibraryMolarityResult:
    """Convert Qubit/TapeStation ng/uL + average bp to nM using dsDNA MW = 660 g/(mol*bp)."""
    conc = _validate_positive_scalar("concentration_ng_ul", concentration_ng_ul, allow_zero=False)
    bp = _validate_positive_scalar("avg_fragment_bp", avg_fragment_bp, allow_zero=False)
    target_nm = _validate_positive_scalar("target_loading_nm", target_loading_nm, allow_zero=False)
    total_ul = _validate_positive_scalar("target_pool_volume_ul", target_pool_volume_ul, allow_zero=False)

    molarity_nm = (conc * 1e6) / (660.0 * bp)
    req_ul = (target_nm * total_ul) / molarity_nm
    warns: List[str] = []
    feasible = True
    if req_ul > total_ul:
        feasible = False
        warns.append(
            f"Library stock ({molarity_nm:.2f} nM) is below target loading ({target_nm:.2f} nM)."
        )
        dil_ul = 0.0
    else:
        dil_ul = total_ul - req_ul
        if req_ul < 0.5:
            warns.append(f"Pipetting volume ({req_ul:.2f} uL) < 0.5 uL; pre-dilute stock before pooling.")

    return LibraryMolarityResult(
        concentration_ng_ul=conc,
        avg_fragment_bp=bp,
        molarity_nm=molarity_nm,
        target_loading_nm=target_nm,
        target_pool_volume_ul=total_ul,
        library_volume_ul=req_ul,
        diluent_volume_ul=dil_ul,
        feasible=feasible,
        warnings=tuple(warns),
    )


def plan_adapter_ligation(
    dna_mass_ng: float,
    avg_insert_bp: float,
    adapter_stock_um: float = 15.0,
    molar_ratio_adapter_to_insert: float = 10.0,
) -> AdapterLigationResult:
    """Compute pmol insert and adapter volume for NGS adapter ligation."""
    mass = _validate_positive_scalar("dna_mass_ng", dna_mass_ng, allow_zero=False)
    bp = _validate_positive_scalar("avg_insert_bp", avg_insert_bp, allow_zero=False)
    stock_um = _validate_positive_scalar("adapter_stock_um", adapter_stock_um, allow_zero=False)
    ratio = _validate_positive_scalar("molar_ratio_adapter_to_insert", molar_ratio_adapter_to_insert, allow_zero=False)

    insert_pmol = (mass * 1000.0) / (660.0 * bp)
    adapter_pmol = insert_pmol * ratio
    adapter_ul = adapter_pmol / stock_um
    return AdapterLigationResult(
        dna_mass_ng=mass,
        avg_insert_bp=bp,
        insert_pmol=insert_pmol,
        molar_ratio=ratio,
        adapter_pmol_required=adapter_pmol,
        adapter_stock_um=stock_um,
        adapter_volume_ul=adapter_ul,
    )


def plan_spri_cleanup(
    sample_volume_ul: float,
    mode: str = "single",
    ratio_low: float = 0.8,
    ratio_high: Optional[float] = None,
    elution_volume_ul: float = 22.0,
) -> SPRICleanupResult:
    """Plan single-sided or double-sided SPRI (AMPure/SPRIselect) magnetic bead size selection."""
    vol = _validate_positive_scalar("sample_volume_ul", sample_volume_ul, allow_zero=False)
    elute = _validate_positive_scalar("elution_volume_ul", elution_volume_ul, allow_zero=False)
    mode_norm = str(mode).strip().lower()
    if mode_norm not in ("single", "double"):
        raise ValueError(f"mode must be 'single' or 'double' (got {mode!r}).")

    r1 = _validate_positive_scalar("ratio_low", ratio_low, allow_zero=False)
    if not (0.4 <= r1 <= 2.5):
        raise ValueError(f"SPRI ratio must lie in [0.4, 2.5] (got {r1}).")

    if mode_norm == "single":
        bead1 = vol * r1
        cutoff = "~150 bp+" if r1 >= 1.5 else ("~250 bp+" if r1 >= 0.8 else "~450 bp+")
        return SPRICleanupResult(
            sample_volume_ul=vol,
            mode="single",
            ratio_first=r1,
            ratio_second=None,
            first_bead_ul=bead1,
            second_bead_ul=None,
            elution_volume_ul=elute,
            expected_size_desc=f"Left-side cleanup {r1:.2f}x ({cutoff})",
        )

    if ratio_high is None:
        raise ValueError("Double-sided SPRI requires ratio_high > ratio_low.")
    r2 = _validate_positive_scalar("ratio_high", ratio_high, allow_zero=False)
    if not (0.4 <= r2 <= 2.5) or r2 <= r1:
        raise ValueError(f"For double-sided SPRI, ratio_low < ratio_high <= 2.5 required (got {r1}, {r2}).")

    # Right-side cut: bind larger undesired DNA to r1*vol beads, transfer supernatant, add (r2 - r1)*vol beads
    bead1 = vol * r1
    bead2 = vol * (r2 - r1)
    return SPRICleanupResult(
        sample_volume_ul=vol,
        mode="double",
        ratio_first=r1,
        ratio_second=r2,
        first_bead_ul=bead1,
        second_bead_ul=bead2,
        elution_volume_ul=elute,
        expected_size_desc=f"Double-sided selection {r1:.2f}x-{r2:.2f}x (remove long, recover target)",
    )


def _hamming_distance(a: str, b: str) -> int:
    n = min(len(a), len(b))
    return sum(1 for i in range(n) if a[i] != b[i]) + abs(len(a) - len(b))


def _normalize_barcode(seq: Any, label: str) -> str:
    s = str(seq or "").strip().upper()
    if s and any(ch not in "ACGT" for ch in s):
        raise ValueError(f"Invalid nucleotide in {label} barcode: {seq!r}")
    return s


def plan_multiplex_pool(
    libraries: Sequence[Mapping[str, Any]],
    target_pool_nm: float = 4.0,
    total_pool_volume_ul: float = 30.0,
    chemistry: str = "two_channel",
    min_hamming_distance: int = 3,
) -> MultiplexPoolResult:
    """Build equal-molar or weighted NGS multiplex pool and check Hamming collisions + 2-channel G dark cycles."""
    if not libraries or len(libraries) < 1:
        raise ValueError("libraries must contain at least 1 library entry.")
    t_nm = _validate_positive_scalar("target_pool_nm", target_pool_nm, allow_zero=False)
    t_vol = _validate_positive_scalar("total_pool_volume_ul", total_pool_volume_ul, allow_zero=False)
    if min_hamming_distance < 1:
        raise ValueError("min_hamming_distance must be >= 1.")
    chem = str(chemistry).strip().lower()
    if chem not in ("two_channel", "four_channel", "one_channel"):
        raise ValueError(f"Unsupported chemistry {chemistry!r}.")

    parsed: List[Tuple[str, float, str, str, float]] = []
    seen_names = set()
    for idx, lib in enumerate(libraries):
        name = str(lib.get("name") or f"Lib_{idx + 1}").strip()
        if not name:
            raise ValueError(f"libraries[{idx}] has empty name.")
        if name in seen_names:
            raise ValueError(f"Duplicate library name in multiplex pool: {name!r}")
        seen_names.add(name)
        conc = _validate_positive_scalar(f"libraries[{idx}].molarity_nm", lib["molarity_nm"])
        w = _validate_positive_scalar(f"libraries[{idx}].weight", lib.get("weight", 1.0))
        i7 = _normalize_barcode(lib.get("i7_index", ""), f"{name}.i7_index")
        i5 = _normalize_barcode(lib.get("i5_index", ""), f"{name}.i5_index")
        parsed.append((name, conc, i7, i5, w))

    weight_sum = sum(p[4] for p in parsed)
    entries: List[MultiplexLibraryEntry] = []
    sum_lib_ul = 0.0
    warns: List[str] = []
    for name, conc, i7, i5, w in parsed:
        desired_nm = t_nm * (w / weight_sum)
        vol_ul = (desired_nm * t_vol) / conc
        sum_lib_ul += vol_ul
        if vol_ul < 0.5:
            warns.append(f"Library {name!r} volume ({vol_ul:.2f} uL) < 0.5 uL; pre-dilute for accuracy.")
        entries.append(
            MultiplexLibraryEntry(
                name=name,
                molarity_nm=conc,
                i7_index=i7,
                i5_index=i5,
                weight=w,
                library_volume_ul=vol_ul,
            )
        )

    diluent_ul = max(0.0, t_vol - sum_lib_ul)
    if sum_lib_ul > t_vol + 1e-9:
        warns.append(
            f"Combined library volumes ({sum_lib_ul:.2f} uL) exceed target pool volume ({t_vol:.2f} uL)."
        )

    collisions: List[MultiplexCollision] = []
    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            a, b = entries[i], entries[j]
            if a.i7_index and b.i7_index:
                dist_i7 = _hamming_distance(a.i7_index, b.i7_index)
                dual_resolved = False
                if a.i5_index and b.i5_index:
                    dist_i5 = _hamming_distance(a.i5_index, b.i5_index)
                    dual_resolved = dist_i7 >= min_hamming_distance or dist_i5 >= min_hamming_distance
                else:
                    dist_i5 = 0
                if not dual_resolved and dist_i7 < min_hamming_distance:
                    collisions.append(
                        MultiplexCollision(
                            sample_a=a.name,
                            sample_b=b.name,
                            index_type="i7" if not (a.i5_index and b.i5_index) else "dual(i7+i5)",
                            index_a=a.i7_index,
                            index_b=b.i7_index,
                            hamming_distance=dist_i7,
                        )
                    )
                    warns.append(
                        f"Barcode collision: {a.name} ({a.i7_index}) vs {b.name} ({b.i7_index}), Hamming={dist_i7} < {min_hamming_distance}."
                    )

    dark_positions: List[int] = []
    if chem == "two_channel":
        i7_seqs = [e.i7_index for e in entries if e.i7_index]
        if i7_seqs:
            min_len = min(len(s) for s in i7_seqs)
            for pos in range(min_len):
                if all(s[pos] == "G" for s in i7_seqs):
                    dark_positions.append(pos + 1)
            if dark_positions:
                warns.append(
                    f"Illumina 2-channel dark cycle warning: all i7 bases are 'G' at 1-based position(s) {dark_positions}."
                )

    return MultiplexPoolResult(
        entries=tuple(entries),
        diluent_volume_ul=diluent_ul,
        total_pool_volume_ul=max(t_vol, sum_lib_ul),
        target_pool_nm=t_nm,
        chemistry=chem,
        collisions=tuple(collisions),
        dark_cycle_positions=tuple(dark_positions),
        warnings=tuple(warns),
    )


__all__ = [
    "LibraryMolarityResult",
    "AdapterLigationResult",
    "SPRICleanupResult",
    "MultiplexCollision",
    "MultiplexLibraryEntry",
    "MultiplexPoolResult",
    "calculate_library_molarity",
    "plan_adapter_ligation",
    "plan_spri_cleanup",
    "plan_multiplex_pool",
]
