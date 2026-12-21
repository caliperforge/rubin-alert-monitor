import pytest
from alerce.core import Alerce

from alert_monitor import labels

PARENT = {
    "fink": {"11": "sn", "12": "unknown", "13": "unknown", "21": "variable", "22": "agn", "-1": "unknown", "is_sso": "moving"},
    "alerce": {
        "SN": "sn", "SNoffnuclear": "sn", "notSNoffnuclear": "unknown", "asteroid": "moving", "nuclear": "nuclear",
        "off-nuclear": "unknown", "bogus": "unknown", "VS": "variable", "AGN": "agn",
    },
    "lasair": {
        "SN": "sn", "Possible Supernova": "sn", "NT": "nuclear", "Nuclear Transient": "nuclear", "AGN": "agn",
        "Active Galaxy": "agn", "VS": "variable", "CV": "variable", "BS": "variable", "ORPHAN": "unknown", "UNCLEAR": "unknown",
    },
    "antares": {
        "high_snr": "unknown", "siena_mag_coord_cut": "unknown", "lsst_scimma_quality_transient": "unknown", "extragalactic": "unknown",
        "in_LSSTDDF": "unknown", "lc_feature_extractor": "unknown", "iso_forest_anomaly_detection": "unknown",
        "uniform_random_sample": "unknown", "lantern_xgboost_t2.0.7_c0.95": "unknown", "matheson_extreme_vpdf": "variable",
        "dimmers": "variable", "high_flux_ratio_wrt_nn": "unknown",
    },
    "pittgoogle": {
        "Ia": "sn", "non-Ia": "unknown", "DSCT": "variable", "RRL_ab": "variable", "RRL_c": "variable", "RRL_d": "variable",
        "RRL_e": "variable", "CEPH_F": "variable", "CEPH_1O": "variable", "CEPH_Other": "variable", "T2CEPH": "variable",
        "EB_EC": "variable", "EB_ED": "variable", "EB_ESD": "variable", "LPV_Mira_AGB_C": "variable", "LPV_Mira_AGB_O": "variable",
        "LPV_OSARG_AGB": "variable", "LPV_OSARG_RGB": "variable", "LPV_SRV_AGB_C": "variable", "LPV_SRV_AGB_O": "variable",
        "NonVar": "unknown",
    },
    "tns": {
        "SN": "sn", "SN Ia": "sn", "SN Ia-91T-like": "sn", "SN Ia-91bg-like": "sn", "SN Ia-CSM": "sn", "SN Ia-pec": "sn",
        "SN Iax[02cx-like]": "sn", "SN Ib": "sn", "SN Ib-pec": "sn", "SN Ibn": "sn", "SN Ib/c": "sn", "SN Ic": "sn", "SN Ic-BL": "sn",
        "SN Ic-pec": "sn", "SN Icn": "sn", "SN II": "sn", "SN II-pec": "sn", "SN IIb": "sn", "SN IIL": "sn", "SN IIn": "sn",
        "SN IIP": "sn", "SLSN-I": "sn", "SLSN-II": "sn", "SLSN-R": "sn", "AGN": "agn", "QSO": "agn",
        "CV": "variable", "Nova": "variable", "Varstar": "variable", "M dwarf": "variable", "LBV": "variable",
    },
}


def test_table_is_parent_table():
    assert labels.TABLE == PARENT


def test_normalise_every_parent_entry():
    for broker, table in PARENT.items():
        for raw, label in table.items():
            assert labels.normalise(broker, raw) == label


def test_normalise_unmapped_is_unknown():
    assert labels.normalise("fink", "31") == "unknown"
    assert labels.normalise("alerce", "Periodic-Other") == "unknown"


def test_unmapped_counts_only_missing_raw():
    records = [{"labels": [{"broker": "fink", "raw": "31"}]}, {"labels": [{"broker": "fink", "raw": "-1"}]}]
    assert labels.unmapped(records) == {"fink": {"31": 1}}


@pytest.mark.live
def test_every_alerce_lsst_class_is_mapped():
    result = Alerce().query_classes("stamp_classifier_rubin_beta", "2.0.1", survey="lsst")
    assert {c["name"] for c in result} <= set(labels.TABLE["alerce"])
