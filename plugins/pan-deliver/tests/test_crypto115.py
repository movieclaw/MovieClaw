"""115 秒传报文（AES / LZ4 / token）的离线测试。

期望值由一个独立的公开实现 p115cipher 0.0.6 在固定时间戳下生成，
用来确认本插件自带的 AES / token 计算与 115 实际要求一致。
"""

from __future__ import annotations

import json

import pytest

from pan_deliver.crypto115 import (
    aes_cbc_decrypt,
    aes_cbc_encrypt,
    decrypt_response,
    k_ec,
    make_upload_payload,
)

#: p115cipher 生成的固定样本（now=1700000000）
PAYLOAD = {
    "appid": 0,
    "appversion": "36.2.28",
    "topupload": "true",
    "target": "U_1_0",
    "sign_key": "",
    "sign_val": "",
    "fileid": "D26710D55CA43FB58309B2F3B3E0A09AFAEEAFB9",
    "filename": "[无码破解]IPX-001 测试 ts",
    "filesize": 2971442272,
    "path": "",
    "userid": "1234567",
    "userkey": "ABCDEF0123456789",
}
EXPECTED_K_EC = "HQMOgKF43O7OzaN33hKNAHMAAAAA8VNljtndz1WuYe1G6hIaHPyBAAEAAACWHoRq"
EXPECTED_DATA_SHA256 = "72ba44477904ffba68b5a81042c9544c9aff866fe257c79e4c62242f780ff48a"
#: p115cipher 加密的 LZ4 分块 JSON：{"status":2,"pickcode":"abc123","state":true}
EXPECTED_RESPONSE = (
    "66cecb7f9fbddb5d107475535dd76f10c4fd0ba7c244adf2f0a522b5f894ae54"
    "4ee5dea87340907b89810edf183993fe"
)


def test_aes_fips197_vector():
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    plain = bytes.fromhex("00112233445566778899aabbccddeeff")
    from pan_deliver.crypto115 import _encrypt_block, _expand_key

    cipher = _encrypt_block(plain, _expand_key(key))
    assert cipher.hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"


def test_aes_cbc_nist_vector():
    key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
    iv = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    plain = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a")
    cipher = aes_cbc_encrypt(plain, key, iv)
    assert cipher[:16].hex() == "7649abac8119b246cee98e9b12e9197d"
    assert aes_cbc_decrypt(cipher[:16], key, iv) == plain


def test_k_ec_matches_p115cipher():
    assert k_ec(1700000000).decode() == EXPECTED_K_EC


def test_upload_payload_matches_p115cipher():
    import hashlib

    params, data = make_upload_payload(dict(PAYLOAD), now=1700000000)
    assert params == {"k_ec": EXPECTED_K_EC}
    assert hashlib.sha256(data).hexdigest() == EXPECTED_DATA_SHA256


def test_decrypt_response_lz4():
    assert decrypt_response(bytes.fromhex(EXPECTED_RESPONSE)) == {
        "status": 2,
        "pickcode": "abc123",
        "state": True,
    }


def test_decrypt_response_plain_and_aes_json():
    raw = json.dumps({"status": 2, "pickcode": "x"}).encode()
    assert decrypt_response(raw) == {"status": 2, "pickcode": "x"}
    assert decrypt_response(aes_cbc_encrypt(raw)) == {"status": 2, "pickcode": "x"}


def test_decrypt_response_empty():
    with pytest.raises(ValueError):
        decrypt_response(b"")
