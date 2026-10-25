import csv

import numpy as np
import pytest

from hair_ops.calibration import COLUMNS,fit_csv,write_template
from hair_ops.geometry import helix_parameters


def measurements(path,with_washes=True):
    with path.open('w',newline='') as f:
        writer=csv.writer(f);writer.writerow(COLUMNS)
        for time in [60,180,400,800,1600]:
            for washes in ([0,5,15] if with_washes else [0]):
                k=helix_parameters(24)[0];initial=10.
                amount=.82*(1-np.exp(-time/450))*np.exp(-washes/18)
                writer.writerow([24,0,time,washes,initial,initial+amount*(k-initial)])


def test_synthetic_parameter_recovery_is_labeled_synthetic(tmp_path):
    path=tmp_path/'synthetic.csv';measurements(path)
    result=fit_csv(path,data_source='synthetic')
    assert result['parameters']['tau_set_s']==pytest.approx(450,rel=1e-5)
    assert result['parameters']['max_setting']==pytest.approx(.82,rel=1e-5)
    assert result['parameters']['wash_decay_cycles']==pytest.approx(18,rel=1e-5)
    assert result['data_source']=='synthetic' and result['rmse_curvature_m_inv']<1e-6
    assert any('no experimental' in x for x in result['warnings'])


def test_no_wash_measurements_do_not_claim_identified_wash_decay(tmp_path):
    path=tmp_path/'data.csv';measurements(path,False)
    result=fit_csv(path)
    assert not result['wash_decay_fitted'] and result['parameters']['wash_decay_cycles']==20


def test_empty_template_is_not_an_experiment(tmp_path):
    path=tmp_path/'template.csv';write_template(path)
    with pytest.raises(ValueError,match='four'):fit_csv(path)
    with pytest.raises(FileExistsError):write_template(path)
