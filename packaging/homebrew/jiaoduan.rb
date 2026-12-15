class Jiaoduan < Formula
  include Language::Python::Virtualenv

  desc "Screenshot-free AI browser and UI layer over Chrome CDP and macOS Accessibility"
  homepage "https://github.com/mooyee0929/jiaoduan"
  # Replace url/sha256 with the tagged release sdist from PyPI or GitHub Releases.
  url "https://github.com/mooyee0929/jiaoduan/archive/refs/tags/v0.1.0.tar.gz"
  sha256 "REPLACE_WITH_TAG_TARBALL_SHA256"
  license "PolyForm-Noncommercial-1.0.0"

  depends_on "python@3.13"

  def install
    virtualenv_install_with_resources
  end

  def caveats
    <<~EOS
      Run first-time setup and diagnostics:
        jiaoduan init
        jiaoduan doctor

      Optional PDF extraction and macOS native app support:
        #{libexec}/bin/pip install 'jiaoduan[mac,pdf]'
    EOS
  end

  test do
    assert_match "jiaoduan", shell_output("#{bin}/jiaoduan doctor --json")
  end
end
