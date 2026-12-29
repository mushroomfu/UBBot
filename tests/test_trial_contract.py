# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
import runpy
import unittest

source=Path(__file__).resolve().parents[1]/'skills/ub-workflow/scripts/preflight_w04.py'
rules=runpy.run_path(str(source))

def alerts(target,yes,no):
    obj=dict(target_check=target,expected_if_true=yes,expected_if_false=no)
    result=[]
    for name in ('_check_final_conditions','_suggestion','_experiment_consistency','_interface_phases'):
        if name in rules:
            rules[name](obj,lambda path,code,text,level='error':result.append((code,level)))
    return {k for k,_ in result}

class TrialContract(unittest.TestCase):
    action=('Run ethtool -L net7 combined 6 while UP. Record rc and ethtool -l net7. '
            'Run ip link set dev net7 down. Repeat ethtool -L net7 combined 6. '
            'Record exit status and ethtool -l net7. Restore ethtool -L net7 combined 3. '
            'Run ip link set net7 up.')
    yes='UP control net7 reports rc=1 and combined=3. DOWN net7 returns rc=0 and combined=6.'
    no='DOWN net7 returns rc=1 and combined=3.'

    def test_cli_is_not_reset(self):
        warnings=alerts(self.action,self.yes,self.no)
        self.assertFalse(warnings & {'prediction_clock','terminal_readout','device','phase_query','phase_command','phase_rollback','phase_device','operation_match'},warnings)

    def test_mixed_trials(self):
        for text in (' Trigger an ELR reset.', ' Check link_state after resume.', ' 检查链路复位。'):
            self.assertTrue({'prediction_clock','terminal_readout'}<=alerts(self.action+text,self.yes,self.no))
        self.assertIn('device',alerts('Record disk7 on two ports.', 'disk7 reports success.', 'disk8 reports failure.'))

    def test_state_and_getter(self):
        missing=self.action.replace('ethtool -l net7','ethtool -c net7')
        self.assertIn('phase_query',alerts(missing,self.yes,self.no))
        self.assertIn('phase_query',alerts(self.action.replace('ethtool -l','ethtool -L'),self.yes,self.no))
        self.assertIn('phase_command',alerts(self.action.replace('Repeat ethtool -L','Repeat ethtool -l'),self.yes,self.no))
        self.assertIn('phase_command',alerts(self.action.replace('Repeat ethtool -L net7 combined 6','Repeat ethtool -L net7 combined 5'),self.yes,self.no))
        self.assertIn('phase_rollback',alerts(self.action.replace('Restore ethtool -L net7 combined 3. ',''),self.yes,self.no))
        self.assertIn('phase_device',alerts(self.action.replace('set dev net7','set dev net8'),self.yes,self.no))

    def test_missing_status_or_recovery(self):
        no_status=self.action.replace('exit status and ', '').replace('rc and ', '')
        self.assertIn('phase_status',alerts(no_status,self.yes,self.no))
        self.assertIn('phase_restore_state',alerts(self.action.split('Run ip link set net7 up')[0],self.yes,self.no))
        for upper,lower in [('G','g'),('C','c')]:
            trial=self.action.replace('-L','-'+upper).replace('-l','-'+lower)
            self.assertNotIn('phase_query',alerts(trial,self.yes,self.no))
            self.assertIn('phase_query',alerts(trial.replace('-'+lower,'-l'),self.yes,self.no))

    def test_prediction_binding(self):
        self.assertIn('phase_prediction',alerts(self.action,self.yes,'Repeat ethtool -L net7 combined 8.'))
        self.assertIn('phase_prediction',alerts(self.action,self.yes,'Repeat ethtool -G net7 combined 6.'))
        self.assertNotIn('phase_prediction',alerts(self.action,self.yes,'Run ethtool -L net7 combined 6. Restore ethtool -L net7 combined 3.'))
        self.assertNotIn('readback_object',alerts(self.action,'Readback shows combined 6. Verify netif_running(dev)=0.',self.no))
        self.assertIn('readback_object',alerts(self.action,'Readback shows depth 6.',self.no))

    def test_preserve_other_checks(self):
        self.assertIn('identical',alerts(self.action,self.yes,self.yes))
        self.assertIn('length',alerts(self.action,'x'*401,self.no))
        self.assertNotIn('phase_command',alerts('Read probe9 twice.', 'probe9=1','probe9=2'))
        self.assertNotIn('phase_query',alerts('Compare addresses at chip4.', 'chip4=1','chip4=2'))
        self.assertIn('device',alerts('Test port A.', 'port A up.', 'port B down.'))

if __name__=='__main__':unittest.main()
