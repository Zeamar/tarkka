# SPDX-License-Identifier: GPL-3.0-or-later
"""Tesseract's models: downloading, listing and deleting them (ADR 0038).

The models are tessdata_fast's, one file per language, downloaded on request
from GitHub at a pinned commit and checked against the size and SHA-256
recorded here (:func:`tarkka.core.downloads.download_file`). They are kept
in a ``tessdata`` folder inside the speech models' folder
(``~/.local/share/tarkka/models/tessdata`` on Linux,
``%LOCALAPPDATA%\\tarkka\\models\\tessdata`` on Windows), which is what
FFmpeg's ``ocr`` filter is given as its ``datapath``.

Downloading and deleting block and are meant to run in a worker thread
(deleting is quick enough for the GUI thread).
"""

from __future__ import annotations

import contextlib
from pathlib import Path

from tarkka.core.downloads import (
    DownloadError,
    ModelFile,
    Progress,
    default_models_dir,
    download_file,
    is_downloaded,
    part_path,
)
from tarkka.core.ocr.languages import LANGUAGES, language_name
from tarkka.core.subtitles.ffmpeg import CancelToken

#: tessdata_fast at its last commit (2024-08-01).
_TESSDATA = (
    "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/"
    "87416418657359cb625c412a48b6e1d6d41c29bd/"
)
SUFFIX = ".traineddata"

#: Size and SHA-256 of each language's model at that commit.
_MODELS: dict[str, tuple[int, str]] = {
    "afr": (2_652_786, "126d480bfae95be2a911ed4916465e27bde75fea2da631e21b96762e5f239646"),
    "amh": (5_470_094, "3ec3311833a108e07d58a1152b00c0cf1848752e4f85769d46e8ca2b718a2ccc"),
    "ara": (1_432_056, "e3206d3dc87fd50c24a0fb9f01838615911d25168f4e64415244b67d2bb3e729"),
    "asm": (2_045_427, "299c7f6135ac72ca4820d4c39e3cf65b32b24127fc78c4938d11153adbb9fa77"),
    "aze": (3_524_799, "a365310848aecb739f19369cb3831d4660fcd9345d798e91a3042455f9ccc9f0"),
    "aze_cyrl": (1_943_672, "2e96ab67817819e14a3a2d6250261130457c8e78dde3077841ab391fe003551c"),
    "bel": (3_692_098, "9c6668a0b202f3dcfe074b64620d108e1902ca7498a40b5a11b4a3da6112d58f"),
    "ben": (855_841, "31163084c279aaebd376216f0c3d5c17ad4b5fee8db49dae79c20000b5de5964"),
    "bod": (1_966_440, "1aab1db8dae337dfc8fa0f94a1c137c47e4c7857c3e6b30093ec726cef912a0b"),
    "bos": (2_498_242, "6cc8cc87cf1afbfa6a41febb725dbadb14bed96a46685906440a6eb8a7892f04"),
    "bre": (6_335_007, "db8b31f76b986d63b82dfff9e84e252bf5f7dc53d9128167aaab18b3ec96dd49"),
    "bul": (1_675_212, "aebc9b0fcc8cfaf8a9f38a02bb7b85052bd850744696a2c11cf0081820e5b21e"),
    "cat": (1_146_012, "250db73cd5b380d2798581295dc12f20d0828cdb335a65d833d12dfdbf57117d"),
    "ceb": (716_214, "346a39de801495c93ece6656d018d7d19d298af7db42d82ebae99dfe8ee14961"),
    "ces": (3_795_684, "934bcaf97ef3348413263331131c9fa7f55f30db333c711929c124fb635f7e1b"),
    "chi_sim": (2_469_156, "a5fcb6f0db1e1d6d8522f39db4e848f05984669172e584e8d76b6b3141e1f730"),
    "chi_tra": (2_366_642, "529c5b5797d64b126065cd55f2bb4c7fd7b15790798091b1ff259941a829330b"),
    "chr": (374_944, "a4da60d844ebb9dbaeb8843a92290083c1fd275b167fc9c9686d790ccd311fab"),
    "cos": (2_299_099, "018952d1b4b3d4fd6ee5ebbacf90603c9cef6221951359937c274fe1f190f8d3"),
    "cym": (2_208_919, "7f6ee3374749645a7c92dfe773f5c3d6492194d371712ecfd775edc53c363fb4"),
    "dan": (2_580_059, "acb1fd074487a31d1294fcdfd7d7c673467ffd8aeacb2ccd61ebcbf04eb4e2fa"),
    "deu": (1_525_436, "19d219bbb6672c869d20a9636c6816a81eb9a71796cb93ebe0cb1530e2cdb22d"),
    "div": (1_774_535, "06051412588963b34b663cc59a468dbf10753329f015ccd574ee711e8c6b84c3"),
    "dzo": (449_596, "364d244fad3f8d4438c9f7ee7642b9b876a4620cf76c0115619b979d6bfef1fa"),
    "ell": (1_419_514, "4fba8a0b461038d51f1c20d043d4f2ac38c4e778f1b90830847f7bd8fa3ba726"),
    "eng": (4_113_088, "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"),
    "epo": (4_728_393, "71181a6a07af3812aeedfa1aa993623424f4b8a6aac3e271b36ec11774e674d9"),
    "est": (4_458_101, "515d4a773682b286369511e83fe412bcff16a92a886f99c761c1d760a7e30456"),
    "eus": (5_175_921, "40e7418296c355d9fd9ca843d115c51e740089e576e887443e61704823cd6624"),
    "fao": (3_439_772, "0ed46203c283c952b7de0530d1c6e6ac9a25a79773fb89cadd149275ffea9a80"),
    "fas": (431_500, "db1c0a91208aff00d3cf1ed2c1d23f76419afd5f024688b4f71adc3f2ce4a505"),
    "fil": (1_841_715, "2b17f68014ab44b88b5e2334ebcd0ce0090d9af7c6fbef6fab22e0bbd9a934dd"),
    "fin": (7_865_732, "61a04cd62b507c3d9ae0e1cda399e6715ebf49dea9df47897c8acdcd3bd3e13c"),
    "fra": (1_130_365, "ced037562e8c80c13122dece28dd477d399af80911a28791a66a63ac1e3445ca"),
    "fry": (1_906_018, "7c9dbc47ef3848e33b623d1b927dd4d998ed39ff750fbc0f14aeb0f627b5da15"),
    "gla": (3_068_307, "cb7b206d9f56b601d1666683ea8a516c8bb9c04362dbb874fc9665b339b72adf"),
    "gle": (1_181_824, "2fe9ba6119aac7e2a20d6cfb69ed91afe9520f41bc7e3a903f84280f2663858d"),
    "glg": (2_554_555, "7947619c5544d86849f563bd737ad90dbea9f5319fbd838c4747a7a1cd40b260"),
    "guj": (1_418_394, "fa69658614b4946a9afae8853d67e0689838803dfa3d12c2e35ec53ee6f8df34"),
    "hat": (1_976_902, "842e489a0e0eb12c72b5cb12e9e6624aae5928de1d097d76445474c263ce8b5a"),
    "heb": (961_404, "11f9e43ab227f786352a50f75c94c2e9906f1baba86d93276da19da7ce0904db"),
    "hin": (1_122_751, "4c73ffc59d497c186b19d1e90f5d721d678ea6b2e277b719bee4e2af12271825"),
    "hrv": (4_103_348, "9e515d9832ce259dbab550b1cc6b998f8b929faf2edacaaca981b05adb130571"),
    "hun": (5_296_273, "35067e7cfe102dcdc953f9a758fdfaa6296b17a1ee6d874ee780fa306430b9fb"),
    "hye": (3_463_717, "b701d0d95799a716143dedb0197504e56f27a1bb133d6607ff5778c6988cb67c"),
    "iku": (2_802_266, "81ef16ee0fa0a3548c8a2d1ff10786e3278b6720e51cefd9a81a506f52660223"),
    "ind": (1_122_661, "69786901da87ab8766c1ea7fbb10b28f2110c14da3f6c8f2735df131fba95d88"),
    "isl": (2_278_973, "5ec828c363f3f0062c3caf08216677cf5f3c0c981b05fab445123a16b98f10a9"),
    "ita": (2_701_314, "b8f89e1e785118dac4d51ae042c029a64edb5c3ee42ef73027a6d412748d8827"),
    "jav": (2_982_741, "46107b6bed3bf2d9617e5e192e52524e368242543fead1a7175c363dddd400f2"),
    "jpn": (2_471_260, "1f5de9236d2e85f5fdf4b3c500f2d4926f8d9449f28f5394472d9e8d83b91b4d"),
    "kan": (3_608_331, "bd31e6b6ae93271e3bcf5383d306d8eefbb91542937cd6d735a5930c970e61d8"),
    "kat": (2_524_769, "557abb6f1c68bc1b286f1bdd00bb6b82f85a427a91899807dab6c2f6c7986731"),
    "kaz": (4_734_644, "fcc01eed3815a42b9c6321c4c9d3606f39b166cbf95ade98b7d8d12063eae53d"),
    "khm": (1_446_926, "47f110575341b322052f3becbefee61a3ecf1ef549352b5d4d33d28afe30d099"),
    "kir": (9_928_497, "9777956300900b528d26932cf80693f95e75143433fb851d567194bcc38a31ae"),
    "kmr": (3_568_615, "a3ef2daa828399ca8d6ae69edfa21ed21aa5abb3f868e2024d3235406312e7b6"),
    "kor": (1_677_415, "6b85e11d9bbf07863b97b3523b1b112844c43e713df8b66418a081fd1060b3b2"),
    "lao": (6_386_744, "20124962e93e68121e02c49a949d1f9df5db87dd62e5e4aa578362ca532444f8"),
    "lav": (2_717_247, "7d9eaf22254b381f18b806cd6cb647862a397a7221adbce3e22cc421793a8847"),
    "lit": (3_154_896, "1e383df5b055583bc01cb5764ecdf74c540753f2cb3f8205e7105361da4bc989"),
    "ltz": (2_606_426, "5516a78efa30c050da7eb0727fec3de59670c19735c00678a67fdad98e4b3ec1"),
    "mal": (5_275_996, "bd05cbf1b197e7810d2903419aedb06f9ef77bfedf50b358673c1d18d707cdb4"),
    "mar": (2_118_233, "0ba3f2d116972e72fe9e176bc84c38e81dfb6670f4ed1f7f6c8e16a27da7cb61"),
    "mkd": (1_600_188, "58622bf154830fa62103359938564aeb8112b929759e22a48224f3ecfaac34c6"),
    "mlt": (2_308_796, "3040b443d5d49e4183da0eaaf58d1033c3a616153d35d2342a56777f9bbb31c7"),
    "mon": (2_137_042, "a151a3806d61ac43619cd383896d551ba5c3b07388ffec6fc83c8c604d677570"),
    "mri": (862_973, "8552be985e8fa0210d6d815d736151d645089b590a56f2d92391fb864e8bf9c9"),
    "msa": (1_747_801, "e41a3e5febfec50c90371eb1cbb17a48b10cad387900e3420b1f134c1b766cba"),
    "mya": (4_640_561, "02aa6c25cfe9e583fa7b5d4131eac948f962308983f0f397df077dea58212b03"),
    "nep": (1_002_911, "280ba9450b4f21afbf5985e0de87857b75a972577c50ef0603c141ddde4f1cb8"),
    "nld": (6_050_296, "ced0e5e046a84c908a6aa7accbef9a232c4a5d9a8276691b81c6ee64d02963f6"),
    "nor": (3_610_079, "0451eb4f8049ae78196806bf878a389a2f40f1386fe038568cf4441226ba6ef2"),
    "oci": (6_322_087, "747b9be4c5b80b4c730ce4f426a3b85060a1bb0de54cd566fcbdcb7f407940c9"),
    "ori": (1_480_066, "36f3135e61d501a3acfad41f5fe60b8e791274fff4c5375c969fdcca980cdbac"),
    "pan": (497_721, "1ec0907fc3534065ea9ae190c6bb7ec9e5c74fd9d2fa996aaec7407f11ad8131"),
    "pol": (4_765_518, "c4476cdbc0e33d898d32345122b7be1cbf85ace15f920f06c7714756e1ef79b2"),
    "por": (1_982_756, "c4932b937207a9514b7514d518b931a99938c02a28a5a5a553f8599ed58b7deb"),
    "pus": (1_772_087, "f15550bfe3a20ca781cf5afb7b2af6ee769c6521cf4bb990848e72856b484600"),
    "que": (5_026_336, "9a3f78b010254ae237a7ca89e65e6d0c349221e437ac1575df1877e63a76bf57"),
    "ron": (2_376_323, "9adfde6b51ba4b97efd10ea37c3070fd3fc2bad7815e81f5c3c198cd96216cc9"),
    "rus": (3_861_738, "e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225"),
    "sin": (1_727_413, "bc75c6df2375a30c9f7e759fa7d4b58ae3ecf9ce72668a702d01acb13e551422"),
    "slk": (4_427_661, "fbcc400a9c74c6a13d922fcb1211b655d1b165387b675ed75cd2dbd756b974a5"),
    "slv": (3_003_829, "b937632c17ce5fdf20535d25feec044da10a0c4c8234f4302d5606fd671cf60d"),
    "snd": (1_694_035, "f25cae3b325b0a6dc4dd5d8aeb3ac40b129a18bdd92666317022ee198f7878a7"),
    "spa": (2_294_433, "6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464"),
    "sqi": (1_874_705, "1d89621d9afe8ddf35b403ecf8951edea52c3a960d241f287b1a7b2c5ba8daac"),
    "srp": (2_149_931, "aa41ae3d9cc705e60d398ab38a5c3cc8b772c0d420c7d4f0859beb13d0e321b6"),
    "srp_latn": (3_281_787, "54b2e001bd8a336bdffc249c1487b8b7cb712f0a031f2551930ba050ebefa2a0"),
    "sun": (1_369_500, "fa939213b005b3477a1032b7222f63cd0b0ac486f83fd9554caf653d6e6c6ffe"),
    "swa": (2_167_651, "395439d1ec308535066cbaea9b15e0e4cc81f8609170af76ab7e7e8d3ec42f3e"),
    "swe": (4_167_034, "f7304988d41f833efebcc2d529df54b1903ecebbc3da1faabd19a0fddd4fe586"),
    "syr": (2_207_208, "7435b43466da8343619bdc43c4da8dc8581f21aab3337fa1bd22ed8a8c10af04"),
    "tam": (3_237_963, "d02fbec24be4b07e32e80d0ccfc3b6b67a3c5d61c9d0a7c8532677990912c6ec"),
    "tat": (1_072_896, "7ad946d753f4b9688e4e4bcf525a931f486da4aaa9020e32b6a7262718bdf093"),
    "tel": (2_769_654, "d10691fddd5b67802e1c12800ebb321d3b8bcd8d24a2ac3ff206f93188c04ab5"),
    "tgk": (2_602_685, "7b32ed1374649b9b44b9a20ed07f1e86c1e1004c3bd11ce182496a47a18cb321"),
    "tha": (1_072_600, "294227cc2d1292b0acb28d61d4115c88252b96d466ca90b417cf4cf0c67bf07c"),
    "tir": (378_822, "73d7430c22a062b061f603a2c1d70c4ea4aa092f7a932a97921926e15b4fdb3d"),
    "ton": (947_249, "23d36448a3c59499da59502419ffcaa279056fa369a0fa2c798e066321d01bd1"),
    "tur": (4_550_554, "7393381111e1152420fc4092cb44eef4237580d21b92bf30d7d221aad192c6b7"),
    "uig": (2_794_272, "163b360268c39fc69e0c0dc9299c06dfe7a6c51ef8f33766da75022217b69b22"),
    "ukr": (3_825_102, "d59e53e2bded32f4445f124b4b00240fcac7e8044c003ab822ccb94f0b3db59b"),
    "urd": (1_398_718, "62e8250ce2a994106e313a82e26a516a39e2cf159d0ce3c5b5008387fd0d555f"),
    "uzb": (6_470_703, "0e39021eefe692906b50d9bd22e580fa57fe43fa35db6846ad8b6369ddc21ea8"),
    "uzb_cyrl": (1_563_501, "a2fe0b3f0eb4a5e46252470160ad51cc5f3c4c0f390ba67d1911beb0dbe80cc8"),
    "vie": (531_275, "79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1"),
    "yid": (545_606, "f9a3d74076460a505dc0c6b59a0f5bd1108c6436d570954223b3695988d1666d"),
    "yor": (963_400, "17ab3855f1ba9056183759a84e4c11cebf417a7d3c8c2cdcc37537d7fbffba3d"),
}


def model_file(code: str) -> ModelFile:
    """The file of a language's model; ``KeyError`` for a language not offered."""
    size, sha256 = _MODELS[code]
    name = code + SUFFIX
    return ModelFile(name, size, sha256, _TESSDATA + name)


class TextModelStore:
    """The folder of Tesseract's models: what is installed, downloading and deleting."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory if directory is not None else default_models_dir() / "tessdata"

    def path(self, code: str) -> Path:
        return self.directory / (code + SUFFIX)

    def is_installed(self, code: str) -> bool:
        return code in _MODELS and is_downloaded(model_file(code), self.path(code))

    def installed(self) -> list[str]:
        """The installed languages, by name."""
        found = [code for code in LANGUAGES if self.is_installed(code)]
        return sorted(found, key=language_name)

    def size(self, code: str) -> int:
        return model_file(code).size

    def disk_usage(self) -> int:
        """Bytes taken by the installed models."""
        return sum(self.size(code) for code in self.installed())

    def download(self, code: str, token: CancelToken, progress: Progress | None = None) -> None:
        """Download a language's model.

        Raises :class:`~tarkka.core.downloads.DownloadError`, or
        :class:`~tarkka.core.subtitles.ffmpeg.Cancelled` when ``token`` is
        cancelled.
        """
        download_file(model_file(code), self.path(code), token, progress)

    def delete(self, code: str) -> None:
        """Delete a language's model; with the last one also the folder."""
        path = self.path(code)
        try:
            path.unlink(missing_ok=True)
            part_path(path).unlink(missing_ok=True)
        except OSError as exc:
            raise DownloadError(f"Could not delete {path.name}: {exc.strerror}") from exc
        with contextlib.suppress(OSError):
            self.directory.rmdir()  # only when nothing else is in it
        with contextlib.suppress(OSError):
            self.directory.parent.rmdir()  # the models folder, when no speech model is left
