"""Local AWS protocol fixture for production deployment rehearsals.

Synthetic values only. This tests CLI/SDK integration, not AWS IAM or encryption.
Run on a disposable Docker network; never configure a real deployment to use it.
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer

VALUES = {
    "secret-key": "synthetic-production-rehearsal-key-never-use-live",
    "aws-access-key": "synthetic-access-key",
    "aws-secret-key": "synthetic-secret-key",
    "db-user": "bmh_user",
    "db-password": "SyntheticDB@:/Pass123!",
    "db-root-password": "SyntheticRootPass123!",
    "redis-password": "SyntheticRedis@:/Pass123!",
    "domain": "localhost",
    "recaptcha-site-key": "synthetic-recaptcha-site",
    "recaptcha-secret-key": "synthetic-recaptcha-secret",
    "mail-server": "mailpit",
    "mail-username": "synthetic-mail-user",
    "mail-password": "synthetic-mail-password",
    "mail-sender": "sender@example.test",
}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        target = self.headers.get("X-Amz-Target", "")
        if target.endswith("GetParameter"):
            name = json.loads(body)["Name"]
            if (
                not name.startswith("/bmh/prod/")
                or name.rsplit("/", 1)[-1] not in VALUES
            ):
                self.send_response(400)
                self.send_header("Content-Type", "application/x-amz-json-1.1")
                self.end_headers()
                self.wfile.write(
                    b'{"__type":"ParameterNotFound","message":"Unknown synthetic parameter"}'
                )
                return
            result = json.dumps(
                {
                    "Parameter": {
                        "Name": name,
                        "Type": "SecureString",
                        "Value": VALUES[name.rsplit("/", 1)[-1]],
                        "Version": 1,
                    }
                }
            ).encode()
            content_type = "application/x-amz-json-1.1"
        elif b"Action=GetCallerIdentity" in body:
            result = b'<GetCallerIdentityResponse xmlns="https://sts.amazonaws.com/doc/2011-06-15/"><GetCallerIdentityResult><Arn>arn:aws:iam::000000000000:user/rehearsal</Arn><UserId>synthetic</UserId><Account>000000000000</Account></GetCallerIdentityResult><ResponseMetadata><RequestId>synthetic</RequestId></ResponseMetadata></GetCallerIdentityResponse>'
            content_type = "text/xml"
        else:
            self.send_error(400, "Unsupported rehearsal operation")
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(result)))
        self.end_headers()
        self.wfile.write(result)

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
