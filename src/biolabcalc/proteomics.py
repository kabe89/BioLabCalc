"""Proteomics in-silico protease digestion (7 enzymes, proline-block, m/z, GRAVY) and prep."""

from __future__ import annotations

from dataclasses import dataclass
import html
from typing import Dict, List, Sequence, Tuple

from .dose_response import _validate_positive_scalar

_MONO_RESIDUE_MASS: Dict[str, float] = {
    "G": 57.021464, "A": 71.037114, "S": 87.032028, "P": 97.052764, "V": 99.068414,
    "T": 101.047678, "C": 103.009185, "I": 113.084064, "L": 113.084064, "N": 114.042927,
    "D": 115.026943, "Q": 128.058578, "K": 128.094963, "E": 129.042593, "M": 131.040485,
    "H": 137.058912, "F": 147.068414, "R": 156.101111, "Y": 163.063329, "W": 186.079313,
}

_AVG_RESIDUE_MASS: Dict[str, float] = {
    "G": 57.0519, "A": 71.0788, "S": 87.0782, "P": 97.1167, "V": 99.1326,
    "T": 101.1051, "C": 103.1388, "I": 113.1594, "L": 113.1594, "N": 114.1038,
    "D": 115.0886, "Q": 128.1307, "K": 128.1741, "E": 129.1155, "M": 131.1926,
    "H": 137.1411, "F": 147.1766, "R": 156.1875, "Y": 163.1760, "W": 186.2132,
}

_KYTE_DOOLITTLE: Dict[str, float] = {
    "I": 4.5, "V": 4.2, "L": 3.8, "F": 2.8, "C": 2.5, "M": 1.9, "A": 1.8, "G": -0.4,
    "T": -0.7, "S": -0.8, "W": -0.9, "Y": -1.3, "P": -1.6, "H": -3.2, "E": -3.5,
    "Q": -3.5, "D": -3.5, "N": -3.5, "K": -3.9, "R": -4.5,
}

_WATER_MONO = 18.010565
_WATER_AVG = 18.01528
_PROTON_MASS = 1.00727647
_CAM_C_MONO = 57.021464
_CAM_C_AVG = 57.0513
_OX_M_MONO = 15.994915
_OX_M_AVG = 15.9994

# (term='C'|'N', cleavage_residues, proline_blocked)
PROTEASE_RULES: Dict[str, Tuple[str, str, bool]] = {
    "trypsin": ("C", "KR", True),
    "lys_c": ("C", "K", True),
    "arg_c": ("C", "R", True),
    "asp_n": ("N", "D", False),
    "glu_c": ("C", "E", True),
    "chymotrypsin": ("C", "FWYL", True),
    "pepsin": ("C", "FL", False),
}


@dataclass(frozen=True)
class PeptideFragment:
    """Immutable proteolytic peptide with monoisotopic/average masses, m/z z=+1..+4, and GRAVY."""

    sequence: str
    start_1based: int
    end_1based: int
    missed_cleavages: int
    monoisotopic_mass: float
    average_mass: float
    mz_by_charge: Tuple[Tuple[int, float], ...]
    gravy: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "mz_by_charge", tuple(self.mz_by_charge))


@dataclass(frozen=True)
class ProteomicsDigestResult:
    """Immutable in-silico protease digestion map."""

    protease: str
    protein_length_aa: int
    max_missed_cleavages: int
    carbamidomethyl_c: bool
    met_oxidation: bool
    proline_blocked_sites: Tuple[int, ...]
    peptides: Tuple[PeptideFragment, ...]
    sequence_coverage_pct: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "proline_blocked_sites", tuple(int(p) for p in self.proline_blocked_sites))
        object.__setattr__(self, "peptides", tuple(self.peptides))

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            f"<h4>Proteomics Digest ({html.escape(self.protease)})</h4>"
            f"<p><strong>Peptides:</strong> {len(self.peptides)} | "
            f"<strong>Proline-Blocked Sites:</strong> {len(self.proline_blocked_sites)} | "
            f"<strong>Length:</strong> {self.protein_length_aa} aa</p>"
            "</div>"
        )


@dataclass(frozen=True)
class InSolutionDigestResult:
    """Immutable in-solution reduction/alkylation/trypsin digestion + C18 StageTip prep plan."""

    protein_mass_ug: float
    sample_volume_ul: float
    dtt_stock_mm: float
    dtt_volume_ul: float
    iaa_stock_mm: float
    iaa_volume_ul: float
    trypsin_mass_ug: float
    trypsin_volume_ul: float
    acid_quench_volume_ul: float
    stagetip_c18_disks: int

    def _repr_html_(self) -> str:
        return (
            "<div class='biolabcalc-card'>"
            "<h4>In-Solution Proteomics Prep</h4>"
            f"<p><strong>DTT:</strong> {html.escape(f'{self.dtt_volume_ul:.2f}')} &mu;L | "
            f"<strong>IAA:</strong> {html.escape(f'{self.iaa_volume_ul:.2f}')} &mu;L | "
            f"<strong>Trypsin:</strong> {html.escape(f'{self.trypsin_volume_ul:.2f}')} &mu;L | "
            f"<strong>C18 Disks:</strong> {self.stagetip_c18_disks}</p>"
            "</div>"
        )


def _normalize_protein_sequence(sequence: str) -> str:
    seq = "".join(ch for ch in str(sequence or "").upper() if not ch.isspace())
    if not seq:
        raise ValueError("Protein sequence must not be empty.")
    invalid = sorted({ch for ch in seq if ch not in _MONO_RESIDUE_MASS})
    if invalid:
        raise ValueError(f"Unsupported amino acid character(s): {invalid}")
    return seq


def _normalize_protease_name(protease: str) -> str:
    key = str(protease or "").strip().lower().replace("-", "_")
    aliases = {"lysc": "lys_c", "argc": "arg_c", "aspn": "asp_n", "gluc": "glu_c", "v8": "glu_c"}
    key = aliases.get(key, key)
    if key not in PROTEASE_RULES:
        raise ValueError(f"Unknown protease {protease!r}. Supported: {sorted(PROTEASE_RULES.keys())}")
    return key


def _peptide_masses_and_gravy(
    pep: str, carbamidomethyl_c: bool, met_oxidation: bool
) -> Tuple[float, float, float]:
    c_count = pep.count("C")
    m_count = pep.count("M")
    mono = sum(_MONO_RESIDUE_MASS[aa] for aa in pep) + _WATER_MONO
    avg = sum(_AVG_RESIDUE_MASS[aa] for aa in pep) + _WATER_AVG
    if carbamidomethyl_c and c_count:
        mono += c_count * _CAM_C_MONO
        avg += c_count * _CAM_C_AVG
    if met_oxidation and m_count:
        mono += m_count * _OX_M_MONO
        avg += m_count * _OX_M_AVG
    gravy = sum(_KYTE_DOOLITTLE[aa] for aa in pep) / len(pep)
    return mono, avg, gravy


def digest_protein_sequence(
    protein_sequence: str,
    protease: str = "trypsin",
    max_missed_cleavages: int = 1,
    carbamidomethyl_c: bool = True,
    met_oxidation: bool = False,
    min_peptide_length: int = 1,
) -> ProteomicsDigestResult:
    """Digest protein sequence using one of 7 proteases with 0-3 missed cleavages and P-block rules."""
    seq = _normalize_protein_sequence(protein_sequence)
    p_name = _normalize_protease_name(protease)
    if isinstance(max_missed_cleavages, bool) or not (0 <= int(max_missed_cleavages) <= 3):
        raise ValueError("max_missed_cleavages must be an integer between 0 and 3.")
    missed_max = int(max_missed_cleavages)
    if min_peptide_length < 1:
        raise ValueError("min_peptide_length must be >= 1.")

    term, res_set, p_block = PROTEASE_RULES[p_name]
    n = len(seq)
    cut_boundaries: List[int] = [0]
    blocked_sites: List[int] = []

    if term == "C":
        for i in range(n - 1):
            if seq[i] in res_set:
                if p_block and seq[i + 1] == "P":
                    blocked_sites.append(i + 1)
                else:
                    cut_boundaries.append(i + 1)
    else:
        # Cleave N-terminal to residue in res_set (e.g., Asp-N cleaves before D)
        for i in range(1, n):
            if seq[i] in res_set:
                cut_boundaries.append(i)
    cut_boundaries.append(n)

    base_spans = [(cut_boundaries[k], cut_boundaries[k + 1]) for k in range(len(cut_boundaries) - 1)]
    peptides: List[PeptideFragment] = []
    covered = set()

    for missed in range(missed_max + 1):
        for idx in range(len(base_spans) - missed):
            s0 = base_spans[idx][0]
            e0 = base_spans[idx + missed][1]
            pep_seq = seq[s0:e0]
            if len(pep_seq) < min_peptide_length:
                continue
            mono, avg, gravy = _peptide_masses_and_gravy(pep_seq, carbamidomethyl_c, met_oxidation)
            mzs = tuple((z, (mono + z * _PROTON_MASS) / z) for z in (1, 2, 3, 4))
            peptides.append(
                PeptideFragment(
                    sequence=pep_seq,
                    start_1based=s0 + 1,
                    end_1based=e0,
                    missed_cleavages=missed,
                    monoisotopic_mass=mono,
                    average_mass=avg,
                    mz_by_charge=mzs,
                    gravy=gravy,
                )
            )
            if missed == 0:
                covered.update(range(s0, e0))

    cov_pct = (100.0 * len(covered) / n) if n > 0 else 0.0
    return ProteomicsDigestResult(
        protease=p_name,
        protein_length_aa=n,
        max_missed_cleavages=missed_max,
        carbamidomethyl_c=bool(carbamidomethyl_c),
        met_oxidation=bool(met_oxidation),
        proline_blocked_sites=tuple(blocked_sites),
        peptides=tuple(peptides),
        sequence_coverage_pct=cov_pct,
    )


def plan_in_solution_digest(
    protein_mass_ug: float = 100.0,
    sample_volume_ul: float = 50.0,
    enzyme_to_substrate_ratio: float = 50.0,
    dtt_final_mm: float = 10.0,
    dtt_stock_mm: float = 500.0,
    iaa_final_mm: float = 20.0,
    iaa_stock_mm: float = 500.0,
    trypsin_stock_ug_ul: float = 0.5,
) -> InSolutionDigestResult:
    """Calculate DTT/IAA/trypsin/acid quench volumes and C18 StageTip disk count for MS prep."""
    mass_ug = _validate_positive_scalar("protein_mass_ug", protein_mass_ug)
    vol_ul = _validate_positive_scalar("sample_volume_ul", sample_volume_ul)
    ratio = _validate_positive_scalar("enzyme_to_substrate_ratio", enzyme_to_substrate_ratio)
    dtt_f = _validate_positive_scalar("dtt_final_mm", dtt_final_mm)
    dtt_s = _validate_positive_scalar("dtt_stock_mm", dtt_stock_mm)
    iaa_f = _validate_positive_scalar("iaa_final_mm", iaa_final_mm)
    iaa_s = _validate_positive_scalar("iaa_stock_mm", iaa_stock_mm)
    tryp_s = _validate_positive_scalar("trypsin_stock_ug_ul", trypsin_stock_ug_ul)

    if dtt_f >= dtt_s or iaa_f >= iaa_s:
        raise ValueError("Target final DTT/IAA concentration must be less than stock concentration.")

    dtt_vol = (dtt_f * vol_ul) / dtt_s
    vol_after_dtt = vol_ul + dtt_vol
    iaa_vol = (iaa_f * vol_after_dtt) / iaa_s
    trypsin_ug = mass_ug / ratio
    trypsin_vol = trypsin_ug / tryp_s
    total_pre_quench = vol_after_dtt + iaa_vol + trypsin_vol
    # 10% TFA to ~0.5% final quench (~1/19 volume)
    quench_vol = total_pre_quench / 19.0
    # Typical Empore C18 StageTip punch holds ~10-20 ug peptides per disk; cap at conservative 15 ug/disk
    disks = max(1, int((mass_ug + 14.9999) // 15.0))

    return InSolutionDigestResult(
        protein_mass_ug=mass_ug,
        sample_volume_ul=vol_ul,
        dtt_stock_mm=dtt_s,
        dtt_volume_ul=dtt_vol,
        iaa_stock_mm=iaa_s,
        iaa_volume_ul=iaa_vol,
        trypsin_mass_ug=trypsin_ug,
        trypsin_volume_ul=trypsin_vol,
        acid_quench_volume_ul=quench_vol,
        stagetip_c18_disks=disks,
    )


__all__ = [
    "PROTEASE_RULES",
    "PeptideFragment",
    "ProteomicsDigestResult",
    "InSolutionDigestResult",
    "digest_protein_sequence",
    "plan_in_solution_digest",
]
