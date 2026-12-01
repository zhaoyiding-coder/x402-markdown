"""Regenerate the binary fixtures: python tests/make_fixtures.py

article_gbk.html is a GBK-encoded Chinese page that declares the (too small)
gb2312 charset and contains characters that only exist in GBK/GB18030
(e.g. 镕, 喆), the classic failure case for naive decoders.
"""

from pathlib import Path

HERE = Path(__file__).parent / "fixtures"

ZH_BODY = """
<div class="nav"><a href="/">首页</a> | <a href="/news">新闻</a> | <a href="/login">登录</a></div>
<div id="content">
<h1>人工智能助力中文网页内容提取</h1>
<p>近年来，随着大语言模型的快速发展，越来越多的开发者需要把网页内容转换成干净的文本格式。中文网站由于历史原因，仍然大量使用国标编码，这给自动化处理带来了不少麻烦。</p>
<h2>编码问题的由来</h2>
<p>早期的中文网站普遍采用简体中文字符集，后来扩展为更大的字符集。很多网页虽然声明了较小的字符集，实际却使用了扩展字符，例如人名中的“镕”和“喆”字，如果解码方式不对就会出现乱码。</p>
<ul>
<li>第一步：识别网页声明的字符集。</li>
<li>第二步：使用兼容性更好的超集进行解码。</li>
<li>第三步：抽取正文并转换为结构化格式。</li>
</ul>
<table>
<tr><th>编码</th><th>说明</th></tr>
<tr><td>GB2312</td><td>早期简体中文字符集</td></tr>
<tr><td>GBK</td><td>扩展字符集，兼容前者</td></tr>
</table>
<p>更多资料请参阅<a href="https://example.cn/encoding">编码说明文档</a>，其中详细介绍了各种字符集之间的区别与联系。</p>
</div>
<div class="footer">版权所有 2026 示例网站</div>
"""


def page(meta: str) -> str:
    return (
        "<!DOCTYPE html>\n<html>\n<head>\n" + meta + "\n<title>人工智能助力中文网页内容提取_示例新闻网</title>\n</head>\n<body>"
        + ZH_BODY
        + "</body>\n</html>\n"
    )


def main() -> None:
    HERE.mkdir(exist_ok=True)
    (HERE / "article_gbk.html").write_bytes(
        page('<meta http-equiv="Content-Type" content="text/html; charset=gb2312">').encode("gbk")
    )
    (HERE / "article_gbk_nometa.html").write_bytes(page("").encode("gbk"))
    (HERE / "article_utf8_stale_meta.html").write_bytes(page('<meta charset="gb2312">').encode("utf-8"))
    print("fixtures written to", HERE)


if __name__ == "__main__":
    main()
