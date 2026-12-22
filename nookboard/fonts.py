"""The fonts plugins can use, by id. Standard library only, like notation.py.

Plugins use the ids, never the family names, so a font can be replaced here.
"""

FONTS = {
    "body": "Pretendard (기본)",
    "sans": "Noto Sans KR",
    "square": "나눔스퀘어",
    "tech": "IBM Plex Sans KR",
    "soft": "고운돋움",
    "display": "검은고딕",
    "serif": "나눔명조",
    "mono": "D2Coding",
}

# As the files in static/fonts call themselves.
FAMILIES = {
    "body": "Pretendard Variable", "sans": "Noto Sans KR", "square": "NanumSquare_ac", "tech": "IBM Plex Sans KR",
    "soft": "Gowun Dodum", "display": "Black Han Sans", "serif": "NanumMyeongjo", "mono": "D2Coding",
}
