# Changelog

## v1.5.5 (2026-12-17)

### Bug fixes

- Include duke's error message in failed sign-in logs ([`51ac36f`](https://github.com/crash0verride11/aiodukeenergy/commit/51ac36f04604a32f9563a92d0e999ff4e4cadba3))
- Retry when duke's login is disabled ([`d7a7d0b`](https://github.com/crash0verride11/aiodukeenergy/commit/d7a7d0b0bf3297422e2918d8db4223db5ddb9e33))

## v1.5.4 (2026-12-15)

### Bug fixes

- Send the duke app's usage graph flags ([`8d54b77`](https://github.com/crash0verride11/aiodukeenergy/commit/8d54b775f5145f1622b213889ca89710f78628bc))

### Refactoring

- Stop sending srcacctid2 in usage graph requests ([`929c65f`](https://github.com/crash0verride11/aiodukeenergy/commit/929c65fc2f058f9b70d82ae23dada1cdc8827d44))

### Documentation

- Add examples checking usage graph flags and net metering ([`41aedcd`](https://github.com/crash0verride11/aiodukeenergy/commit/41aedcd98886687d4d87dd343b677a39a857a433))
- Legacy extension notes and firefox steps ([`6f6c378`](https://github.com/crash0verride11/aiodukeenergy/commit/6f6c37827dcdcc0ab68f776321a18ac83ea5a501))

## v1.5.3 (2026-12-07)

### Bug fixes

- Keep only the last 4 characters of altacctid in logs ([`8750a2c`](https://github.com/crash0verride11/aiodukeenergy/commit/8750a2c585901713917b82f5e647035e41850b14))

## v1.5.2 (2026-12-06)

### Bug fixes

- Compute monthly usage dates in eastern time ([`30eb4ec`](https://github.com/crash0verride11/aiodukeenergy/commit/30eb4ec95826aa1ef0aef805140e404a00d5717e))
- Report non-json data responses as blocked ([`dd1406f`](https://github.com/crash0verride11/aiodukeenergy/commit/dd1406fc1ec6c8933711cdde198f40103b6f1c2b))
- Release data responses with async with ([`514ad9a`](https://github.com/crash0verride11/aiodukeenergy/commit/514ad9af993f0884362a336a8d81b3ff60cf2c70))

### Documentation

- Lead with manual sign-in and accept the full callback url in browser_auth ([`13908bd`](https://github.com/crash0verride11/aiodukeenergy/commit/13908bdc40c7c3bbf680fedb67607e1450de46f0))

## v1.5.1 (2026-11-26)

### Bug fixes

- Redact customer names such as outagecustomername (#10) ([`1e92ef6`](https://github.com/crash0verride11/aiodukeenergy/commit/1e92ef68599247b39c716094b2abb1cc2f97f4b9))

## v1.5.0 (2026-11-26)

### Features

- Redact personal data from logs and errors ([`9616067`](https://github.com/crash0verride11/aiodukeenergy/commit/961606717621564e2dfe8613ab93c090f6676c6c))

## v1.4.0 (2026-11-25)

### Documentation

- Match example's _post_json override to the library ([`c04dd29`](https://github.com/crash0verride11/aiodukeenergy/commit/c04dd2969484f968a52ef455a095d241fbe3e809))
- Add example checking how duke answers windows before first data ([`6e31239`](https://github.com/crash0verride11/aiodukeenergy/commit/6e31239d905257834acfd021d287b73abb12a7c4))

### Features

- Add get_invoice_pdf ([`618b587`](https://github.com/crash0verride11/aiodukeenergy/commit/618b587248cef4c94f7868e8fde6b64711a7bfc4))

## v1.3.4 (2026-11-24)

### Testing

- Annotate hourly usage test variables for mypy ([`b162dfa`](https://github.com/crash0verride11/aiodukeenergy/commit/b162dfae09822917a082c9c83fbb91788384dd90))

### Bug fixes

- Last hour lost when a duplicate and a missing hour share a window ([`7550813`](https://github.com/crash0verride11/aiodukeenergy/commit/75508134de88cd64d95de63d22de8714dca4b432))
- Hourly temperatures landed on the wrong day ([`68e73bd`](https://github.com/crash0verride11/aiodukeenergy/commit/68e73bdd5da8c315101a86d3a98093ec3028e066))

## v1.3.3 (2026-11-23)

### Bug fixes

- Account details and invoice list endpoints moved ([`3fef486`](https://github.com/crash0verride11/aiodukeenergy/commit/3fef4862390c0147c6a1754e475349bf662a25d6))

### Build system

- Drop python 3.10, replace aioresponses with aiointercept ([`25dd7d7`](https://github.com/crash0verride11/aiodukeenergy/commit/25dd7d7808e09d53e510c6f5ffbb594aedf3f139))

## v1.3.2 (2026-10-30)

### Bug fixes

- Monthly usage moved to account/usage/comparison ([`bcf28b0`](https://github.com/crash0verride11/aiodukeenergy/commit/bcf28b0acecf9095db8ce0f78ffb9616724338cf))

## v1.3.1 (2026-10-29)

### Bug fixes

- Account-list moved to account/list ([`7aabd37`](https://github.com/crash0verride11/aiodukeenergy/commit/7aabd3705783a5c2045d0a38fd23c2d3df90a841))

## v1.3.0 (2026-09-17)

### Bug fixes

- Skip unparseable commits in changelog template ([`d0e9047`](https://github.com/crash0verride11/aiodukeenergy/commit/d0e904717521686df26a10ec8f562b8618809492))

### Features

- Raise dukeenergyblockederror for edge/waf refusals on token exchange ([`714f433`](https://github.com/crash0verride11/aiodukeenergy/commit/714f433b273005610a59a57378b42a0c6d830c0f))

### Refactoring

- Hoist user-agent into per-module constant ([`e04d5b4`](https://github.com/crash0verride11/aiodukeenergy/commit/e04d5b418dcd7093bedb26941431d59d5f8d6f9b))

## v1.2.1 (2026-09-17)

### Refactoring

- Hoist user-agent into per-module constant ([`b65dc40`](https://github.com/crash0verride11/aiodukeenergy/commit/b65dc40af6dc2b9af8ec86e3bc992220d41e758b))

### Bug fixes

- Blocked user agent ([`afb20bb`](https://github.com/crash0verride11/aiodukeenergy/commit/afb20bbf8ea3591fbf98669b4bbb5712efbf5e29))

## v1.2.0 (2026-07-16)

### Documentation

- Fix type checking mypi failures ([`358cd69`](https://github.com/crash0verride11/aiodukeenergy/commit/358cd69749e65a495b8ed4def95f4700484f9948))
- Example get_monthly_usage and get_billing_payment_info methods ([`24f581a`](https://github.com/crash0verride11/aiodukeenergy/commit/24f581a39cd54189b4bc82bf606b8520cc81ed4a))
- Add get_billing_payment_info ([`8134ecc`](https://github.com/crash0verride11/aiodukeenergy/commit/8134ecc97a3420f19f4555954ec05baf9ddec5e4))

### Testing

- Usage_len check fixes ([`3e3bb7c`](https://github.com/crash0verride11/aiodukeenergy/commit/3e3bb7c28d03053c73ddce66a482c58f94744d26))
- Get_billing_payment_info ([`2300b76`](https://github.com/crash0verride11/aiodukeenergy/commit/2300b766058bf73abf69e4f3b27698ce99d83308))
- Uv.lock ([`c18a256`](https://github.com/crash0verride11/aiodukeenergy/commit/c18a256b5e0aa03582fda94a75e30efb85229f8d))

### Bug fixes

- Usage_len regression ([`d642826`](https://github.com/crash0verride11/aiodukeenergy/commit/d6428269891ab97a29668e598a6c30d7f7fabd7c))

### Features

- Billing_payment_info ([`5ebbd31`](https://github.com/crash0verride11/aiodukeenergy/commit/5ebbd31c51210580a8b43c9a7956a21766390495))

### Refactoring

- Add monthly get_energy_usage ([`56cd512`](https://github.com/crash0verride11/aiodukeenergy/commit/56cd512ac8109875a83af736daf8d2383961eca7))

## v1.1.0 (2026-07-13)

### Refactoring

- Commit lint validation ([`15cb240`](https://github.com/crash0verride11/aiodukeenergy/commit/15cb2408fcc86aafd5136a2f99aeea1e0b16fa15))
- Add get_invoice to use in get_monthly_usage ([`13c4f46`](https://github.com/crash0verride11/aiodukeenergy/commit/13c4f468ecdf3b8b8c3d785b474be6278be621c7))

### Testing

- Get_invoice_list ([`d01eabf`](https://github.com/crash0verride11/aiodukeenergy/commit/d01eabfa1d27ac7bb7e8de80ad3b9c1b9ce85035))

### Documentation

- New get_invoices method ([`6b95556`](https://github.com/crash0verride11/aiodukeenergy/commit/6b95556113f95d3c4dfbe6bdc3c5650ff353b18c))

### Features

- Add usage/monthly endpoint ([`955590c`](https://github.com/crash0verride11/aiodukeenergy/commit/955590cf0d33a07cd18bfce698fd3ad748e5f9dc))

## v1.0.0 (2026-07-12)

### Features

- Cma-prod support ([`cac45e8`](https://github.com/crash0verride11/aiodukeenergy/commit/cac45e8c057959b2b24a0ef1c36f30ebbb643e47))
- Safari-extension for macos users ([`b8fe790`](https://github.com/crash0verride11/aiodukeenergy/commit/b8fe790a2a62ee915f869a5595ec76faeccf453e))
- Try version bump again to trigger release ([`c1f073d`](https://github.com/crash0verride11/aiodukeenergy/commit/c1f073dceac481580235be0fe626aa3c4d8acc35))
- Implement new api response and fix duplicate hour handling (#9) ([`ebfeaab`](https://github.com/crash0verride11/aiodukeenergy/commit/ebfeaab8c2806abdba13cb1ae8e376039b37caf7))
- Allow directly calling authenticate (#2) ([`cde5d87`](https://github.com/crash0verride11/aiodukeenergy/commit/cde5d87daea32c40101cc7ef3cf8be7e9f257bbe))
- First version (#1) ([`9369c78`](https://github.com/crash0verride11/aiodukeenergy/commit/9369c787a0efd0f84cb7b81d5a43da1a486861ea))

### Bug fixes

- Readme numbering ([`d89c1ca`](https://github.com/crash0verride11/aiodukeenergy/commit/d89c1ca4790f07db7da36634a974f9a61fd26156))
- Readme lint ([`704f502`](https://github.com/crash0verride11/aiodukeenergy/commit/704f502173728b335e00221c81594924bc00b22c))
- Pre-commit check ([`9c4c792`](https://github.com/crash0verride11/aiodukeenergy/commit/9c4c79282a0e72ed34b6830710aa7003ef7c3bbc))
- Expected_series format check for daily values (#15) ([`5c8aa42`](https://github.com/crash0verride11/aiodukeenergy/commit/5c8aa422d77c40d9b6c89f8753ef66eb04ea0434))
- Update deprecated paths (#8) ([`7509d34`](https://github.com/crash0verride11/aiodukeenergy/commit/7509d34a96edd7c17f5720c89f77fe68a0306302))
- Missing hours come back sometimes that we need to handle (#4) ([`5bd3836`](https://github.com/crash0verride11/aiodukeenergy/commit/5bd38363f0661399d0ca65ea22a66a7dfcec9bf9))
- Fix return types for get_meters and get_accounts (#3) ([`da29eca`](https://github.com/crash0verride11/aiodukeenergy/commit/da29eca72ded229b6a9717251a54633ecc873291))

### Refactoring

- Ios authentication and endpoints (#17) ([`c85d7c0`](https://github.com/crash0verride11/aiodukeenergy/commit/c85d7c0a72d5c4f40d98eed20a3a3c7c81ae7043))
- Implement auth change to auth0 (#13) ([`eba6c40`](https://github.com/crash0verride11/aiodukeenergy/commit/eba6c40a289777d0f13da376c243674b99df2da1))

### Code style

- Apply ruff format ([`cccb745`](https://github.com/crash0verride11/aiodukeenergy/commit/cccb745bab712c7c06e18872e490637a8d418a86))
