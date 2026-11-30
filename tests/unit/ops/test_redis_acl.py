"""The verification stack's Redis users file must give the application exactly the rules production gets."""
import hashlib
import re
import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROOT = Path(__file__).resolve().parents[3]


def rules(text):
    """Each user's rules without the password hash. Redis (before 8.8) rejects any ACL-file line that is not a `user` line, so none is accepted here."""
    for line in text.splitlines():
        assert not line.strip() or line.startswith("user "), f"Redis would refuse this ACL line: {line!r}"
    return {line.split()[1]: re.sub(r"#[0-9a-f]{64}", "#hash", line) for line in text.splitlines() if line.startswith("user ")}


class RedisAclTests(unittest.TestCase):
    def test_the_stack_users_file_matches_the_production_template(self):
        engine = Environment(loader=FileSystemLoader(str(ROOT / "infra/ansible/templates")), undefined=StrictUndefined, trim_blocks=True)
        engine.filters["hash"] = lambda value, algorithm: hashlib.new(algorithm, value.encode()).hexdigest()  # Ansible's filter
        production = engine.get_template("redis.acl.j2").render(
            bmh_environment="staging", bmh_ssm={"/bmh/staging/redis-password": {"Value": "synthetic-test-redis"}})
        stack = (ROOT / "tests/stack/redis.acl").read_text()
        self.assertEqual(rules(stack), rules(production))
        self.assertIn("#" + hashlib.sha256(b"synthetic-test-redis").hexdigest(), stack)


if __name__ == "__main__":
    unittest.main()
