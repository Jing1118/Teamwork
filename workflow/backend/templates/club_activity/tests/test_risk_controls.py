"""由「缺项补齐」自动生成的风险防护验证用例。
每条用例检查对应风险是否声明了具体、可执行的补齐动作与核验方式。
"""
import os
import unittest


PLAN_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "reports", "风险补齐方案.md")


class TestRiskControls(unittest.TestCase):

    def test_risk_01_control_declared(self):
        """风险 1：密码存储加密方式可能存在漏洞"""
        self.assertTrue(os.path.isfile(PLAN_PATH), "缺少风险补齐方案")
        with open(PLAN_PATH, encoding="utf-8") as f:
            plan = f.read()
        self.assertIn("怎么补", plan)
        self.assertIn("可核验", plan)
        self.assertIn('使用强加密算法如bcrypt进行密码加密，确保密码在存储前进行哈希处理，并在比较时使用盐值', plan)
        if 'password':
            # 防护关键词必须在方案中真实出现，防止只写空话
            self.assertTrue(any(k in plan for k in (('pbkdf2', 'sha256', '加密', '散列'))))

    def test_risk_02_control_declared(self):
        """风险 2：登录失败锁定机制可能导致误锁定"""
        self.assertTrue(os.path.isfile(PLAN_PATH), "缺少风险补齐方案")
        with open(PLAN_PATH, encoding="utf-8") as f:
            plan = f.read()
        self.assertIn("怎么补", plan)
        self.assertIn("可核验", plan)
        self.assertIn('实现合理的锁定逻辑，如检查连续失败登录的时间间隔，确保只有在短时间内连续失败才会触发锁定', plan)
        if 'lockout':
            # 防护关键词必须在方案中真实出现，防止只写空话
            self.assertTrue(any(k in plan for k in (('锁定', '失败计数'))))

    def test_risk_03_control_declared(self):
        """风险 3：活动报名数据一致性可能因并发操作而出错"""
        self.assertTrue(os.path.isfile(PLAN_PATH), "缺少风险补齐方案")
        with open(PLAN_PATH, encoding="utf-8") as f:
            plan = f.read()
        self.assertIn("怎么补", plan)
        self.assertIn("可核验", plan)
        self.assertIn('使用数据库事务保证报名操作的原子性，使用乐观锁或悲观锁防止并发修改', plan)
        if 'concurrency':
            # 防护关键词必须在方案中真实出现，防止只写空话
            self.assertTrue(any(k in plan for k in (('Lock', '并发', '超卖'))))

    def test_risk_04_control_declared(self):
        """风险 4：活动取消后报名记录查询可能存在权限问题"""
        self.assertTrue(os.path.isfile(PLAN_PATH), "缺少风险补齐方案")
        with open(PLAN_PATH, encoding="utf-8") as f:
            plan = f.read()
        self.assertIn("怎么补", plan)
        self.assertIn("可核验", plan)
        self.assertIn('在查询报名记录时进行权限检查，确保只有管理员或活动报名者才能查看', plan)
        if 'general':
            # 防护关键词必须在方案中真实出现，防止只写空话
            self.assertTrue(any(k in plan for k in (('校验', '测试', '回滚', '防护'))))


if __name__ == "__main__":
    unittest.main()
