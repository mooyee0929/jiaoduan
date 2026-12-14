"""Reading a page without a browser: our own HTTP request, HTML tree, style check and extractor.

It produces the same data as the extractor that runs inside Chrome, for pages that say what they
have to say without running scripts. The crawler uses it first and falls back to Chrome.
"""
