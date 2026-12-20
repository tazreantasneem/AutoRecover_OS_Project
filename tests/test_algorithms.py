import unittest
from autorecover.recovery.restart_policy import ExponentialBackoff
from autorecover.resources.resource_analyzer import ResourceAnalyzer
from autorecover.diagnosis.diagnoser import FailureDiagnoser

class TestAlgorithms(unittest.TestCase):
    def test_backoff(self):
        b=ExponentialBackoff(1,8)
        self.assertEqual([b.delay(i) for i in range(5)],[1,2,4,8,8])
    def test_average(self):
        a=ResourceAnalyzer(3)
        for x in [10,20,30,40]: a.add(x,x*2)
        self.assertAlmostEqual(a.average_cpu,30)
        self.assertAlmostEqual(a.average_ram,60)
    def test_diagnosis(self):
        d=FailureDiagnoser()
        self.assertEqual(d.classify("heartbeat timeout")["category"],"APPLICATION HANG")

if __name__=="__main__": unittest.main()
