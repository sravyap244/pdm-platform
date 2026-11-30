import json
import os
import ssl
import tempfile

import boto3

REGION = os.environ.get("AWS_REGION", "ap-south-1")


def session(profile=None):
    profile = profile or os.environ.get("AWS_PROFILE")
    return boto3.Session(profile_name=profile, region_name=REGION) if profile else boto3.Session(region_name=REGION)


def secret_json(name, sess=None):
    sess = sess or session()
    return json.loads(sess.client("secretsmanager").get_secret_value(SecretId=name)["SecretString"])


def iot_tls_context(cert_secret, sess=None):
    import certifi
    s = secret_json(cert_secret, sess)
    d = tempfile.mkdtemp(prefix="pdm-iot-")
    cert, key = os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")
    with open(cert, "w") as f:
        f.write(s["certificate_pem"])
    with open(key, "w") as f:
        f.write(s["private_key"])
    ctx = ssl.create_default_context(cafile=certifi.where())
    ctx.load_cert_chain(cert, key)
    return ctx, s["endpoint"]


def msk_iam_config():
    from aws_msk_iam_sasl_signer import MSKAuthTokenProvider
    from kafka.sasl.oauth import AbstractTokenProvider

    class Token(AbstractTokenProvider):
        def token(self):
            return MSKAuthTokenProvider.generate_auth_token(REGION)[0]

    return {"security_protocol": "SASL_SSL", "sasl_mechanism": "OAUTHBEARER", "sasl_oauth_token_provider": Token()}
