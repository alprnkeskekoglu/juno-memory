"""Hashes of every vault-template/protocol file version Juno has shipped.

A vault copy equal to one of these (and different from the current template) was never edited
by hand, so `juno migrate --protocol` may replace it. When you edit a protocol template, append
the new version's hash here and never remove old ones (tests enforce the append).
"""

import hashlib

SHIPPED: dict[str, tuple[str, ...]] = {
    "backlog.md": ("fc564ea12783546eee9cfa0dd11d514487260e3e53fb0e653d388265ca746075",),
    "handoffs.md": (
        "2a4d8f5cd4bf2ecd58bd2e33bef5fab1020b4a0eb1823b451eef86cfb0f36ef1",
        "73cffd01b5dac3251e426a12695b3c33c58b040d7c34304bebad030e7ba2e77d",
        "62b26533b3498c75dd32af4c13dcef1cf31366a96229f4f14125d5ce685f6cae",
        "739028588770bdf18c30aad7f5d5ce6d1f1a8258551dd80efae323dec7051f80",
        "a22a60c80ea58909a09cd9b533a990f8113ba3083fd5d1e9aa7e819a80a0e779",
    ),
    "ideas.md": ("722d5ce96d710b3fed6e1b7a1e4cb4c7289cd5d4abded1710107662d5db87b70",),
    "links.md": (
        "52f6a64781690a136a4638017b1b6a9d5089520b898e9f485d1839fb3ac51dae",
        "a96d656e20fb03c9d071dae893f6cf5859db586d6ff4081ae404e5c43b8da70d",
        "1e0781fcf51c5c6d12ad2b551acab4b5cdb0f6daedde4a2d1424803ce42bcf46",
    ),
    "rules.md": (
        "5b70d10e0727bd2763787ae4314c9b445e9e5d3584cf0a15f2666807bff8ae47",
        "5d0b7d46a8e9e6308286b8185f65aba3fbc6a64dee508d0c0e06f2a8aa6d9c8d",
        "f0f2cadccf9472c6cef6d3cca46c2ef134606e196613713375d9e62c9dad8432",
        "87b72f288c833261bf7f3d87c917996cb771cc2e90c7eac50fa7d5373de68b59",
        "2f25862d96dc89ba5ddae0e123ea74f66c64e7f1df87e296d7f75647a992d856",
        "85578da9660729f82a890dc822a8d240dd8d6d77586a80e40f5d282d2f523e02",
        "99b3824bde821dc1cf9192e8a675e6d33a635cd4f41b8adc2c9a8403c4d44fd5",
        "5ca7368513c1999d6eb1267771e54d00b3a7f92ad4fa0b2eef98e9dfd82ec2e1",
    ),
    "vault-files.md": (
        "02b4850bd756fe2d2b96f6f3bb91beb674a66bf4ef2832424d3415ac2873363e",
        "f1edbf7f3ef1d69b4784b92e577f525b26805816d555cf5471bf67449f3d0355",
        "58f5dc767b64ee9430b8ed747c221f45f6dff5041f9521c00195819d5be0acf5",
        "66221b5e0ad67d26916d9b4df2bc075c2564a6426b0e98116b550ab56949bf3b",
        "d8c74662908a1f787dc0564808df7ae45e504cef58663d32c5a0eea6886dd9ca",
        "6b7bf26cc6bb98d8019ca17f487057ac51aae1409c09c9c86fb634be8048f69c",
        "b4f4283516ff90e23e08832493c4f6a744e58321ddb6af0d2c58221708d8074c",
        "0784c53d8f155de4e5d7e43290ae5f92fcd89bae779447b38375b2587dc8efcc",
        "7283f7d0106b0abe6eee373c5539b1fcbb9ad7e7361fbc134e7d1b34010ca694",
        "8af387db0589bd6425def92b9b320fc6997f08553fc1ac93c45b73b647961295",
        "d4c20289f9ca65b81da697ac5743ffc8f61fe3c5a0db8d0527f5fa764752dd6c",
        "76d6ceb995b89730bc4d2a9a6245057b123d2a739fdd4d94430343c6b0fa7f29",
        "4376bb5d3942d44237e7ae8ca668ff8a67ae468fca274d08aae948e8a0dad659",
        "d1c2e6618ace586f5306d3fd628ebf79dbd9e179e8dd891cc4f4008072a9a488",
        "5077b1f7f0848f094f2321371128513dc229debb4403020abfe3c044946f8bcb",
        "55a1c0bffc36bffa63237cb3fbe628b830232029f8e4dd1dbd156ec90d50bf55",
        "cb558affbbc1e4355a8f4641628d39233babd7c2b0bf683f2ab01e50e32a849f",
        "c7c27e8380b96d19c48769f45716e03dfa0e9127c750b68f323a2c9fbb9ca3a0",
        "595dae2f154e45e51dc20bc1614325753c1f13ceb88bfed3cdd5c7e25b64568e",
        "0a2fe66eba9d133ea1be11923ce29dac72ad26d8f35d05dc3e54add52a31fc84",
    ),
}


def digest(text: str) -> str:
    normal = text.replace("\r\n", "\n").rstrip()
    return hashlib.sha256(normal.encode("utf-8")).hexdigest()


def classify(name: str, template: str, vault: str | None) -> str:
    """current | outdated (an unedited older shipped version) | modified | missing."""
    if vault is None:
        return "missing"
    have = digest(vault)
    if have == digest(template):
        return "current"
    return "outdated" if have in SHIPPED.get(name, ()) else "modified"
