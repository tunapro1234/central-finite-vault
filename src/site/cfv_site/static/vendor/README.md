# vendor/ — paketlenmiş dış kütüphaneler (çalışma anında CDN yok)

## number-flow 0.6.2 (MIT) → number-flow-0.6.2.min.js

Bir kez esbuild ile ES modülü olarak paketlendi (esm-env bağımlılığı içinde):

```sh
mkdir nf && cd nf && npm init -y && npm i number-flow@0.6.2 esbuild@0.25.5
cat > giris.mjs <<'J'
import NumberFlow from 'number-flow';
if (!customElements.get('number-flow')) customElements.define('number-flow', NumberFlow);
export default NumberFlow;
J
npx esbuild giris.mjs --bundle --format=esm --minify --target=es2020 --outfile=number-flow-0.6.2.min.js
```

Gölge DOM'a `<style>` ekler: sayfa CSP'si `style-src 'self' 'nonce-…'` taşır, kokpit.js öğeye `nonce` verir.

## Yazı tipi: ../font/hanken-grotesk-{latin,latin-ext}.woff2 (OFL 1.1, ../font/OFL-HankenGrotesk.txt)

Hanken Grotesk değişken (100–900), Google Fonts latin + latin-ext alt kümeleri. ğ Ğ ş Ş İ ı latin-ext'te;
tests/test_kabuk.py fontTools ile denetler.
