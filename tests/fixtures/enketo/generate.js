/**
 * Encrypts submissions the way Enketo did at three points of its history, to
 * check that all of them can be decrypted. The functions are those of
 * `packages/enketo-express/public/js/src/module/encryptor.js`.
 *
 * node-forge must be installed. From the root of this repository:
 *   node tests/fixtures/enketo/generate.js <path of node-forge> < tests/fixtures/briefcase/encrypted-form-key.pem > tests/fixtures/enketo/submissions.json
 */
const forge = require(process.argv[2])
const fs = require('fs')

const privateKey = forge.pki.privateKeyFromPem(fs.readFileSync(0, 'utf8'))
const publicKey = forge.pki.setRsaPublicKey(privateKey.n, privateKey.e)
const oaepOptions = { md: forge.md.sha256.create(), mgf1: { md: forge.md.sha256.create() } }
const rsaEncrypt = (bytes) => forge.util.encode64(publicKey.encrypt(bytes, 'RSA-OAEP', oaepOptions))

const md5 = (...values) => {
  const md = forge.md.md5.create()
  values.forEach((value) => md.update(value))
  return md.digest()
}

// Before kobotoolbox/enketo#1629
function OverflowSeed(instanceId, symmetricKey) {
  const ivSeedArray = md5(forge.util.encodeUtf8(instanceId), symmetricKey)
    .getBytes()
    .split('')
    .map((item) => item.charCodeAt(0))
  let ivCounter = 0
  this.next = () => {
    ++ivSeedArray[ivCounter % ivSeedArray.length]
    ++ivCounter
    return ivSeedArray.map((code) => String.fromCharCode(code)).join('')
  }
}

// After kobotoolbox/enketo#1629
function Seed(instanceId, symmetricKey) {
  const digest = md5(forge.util.encodeUtf8(instanceId), symmetricKey).getBytes()
  const ivSeed = Uint8Array.from(digest, (char) => char.charCodeAt(0))
  let ivCounter = 0
  this.next = () => {
    ivSeed[ivCounter % ivSeed.length] += 1
    ivCounter += 1
    return forge.util.binary.raw.encode(ivSeed)
  }
}

function encryptContent(content, symmetricKey, seed) {
  const cipher = forge.cipher.createCipher('AES-CFB', symmetricKey)
  cipher.mode.pad = forge.cipher.modes.cbc.prototype.pad.bind(cipher.mode)
  cipher.start({ iv: seed.next() })
  cipher.update(content)
  cipher.finish()
  return cipher.output.getBytes()
}

function encryptRecord({ name, xml, files, SeedClass, isHashUtf8, symmetricKey }) {
  const instanceId = 'uuid:5f0c9d1e-3b1c-4a52-9c11-0f6a4b7d2e10'
  const encode = isHashUtf8 ? forge.util.encodeUtf8 : (text) => text
  const seed = new SeedClass(instanceId, symmetricKey)
  const encryptedKey = rsaEncrypt(symmetricKey)
  const form = { id: 'aFormUid', version: 'vVersionUid' }
  const elements = [form.id, form.version, encryptedKey, instanceId]
  const encryptedFiles = {}

  files.forEach((file) => {
    encryptedFiles[`${file.name}.enc`] = encryptContent(forge.util.createBuffer(file.content, 'raw'), symmetricKey, seed)
    elements.push(`${file.name}::${md5(file.content).toHex()}`)
  })
  encryptedFiles['submission.xml.enc'] = encryptContent(forge.util.createBuffer(xml, 'utf8'), symmetricKey, seed)
  elements.push(`submission.xml::${md5(encode(xml)).toHex()}`)
  const signature = rsaEncrypt(md5(encode(`${elements.join('\n')}\n`)).getBytes())

  const media = files.map((file) => `<media><file type="file">${file.name}.enc</file></media>`).join('')
  return {
    name,
    envelope:
      `<data xmlns="http://opendatakit.org/submissions" encrypted="yes" id="${form.id}" version="${form.version}">` +
      `<base64EncryptedKey>${encryptedKey}</base64EncryptedKey>` +
      `<meta xmlns="http://openrosa.org/xforms"><instanceID>${instanceId}</instanceID></meta>${media}` +
      `<encryptedXmlFile type="file">submission.xml.enc</encryptedXmlFile>` +
      `<base64EncryptedElementSignature>${signature}</base64EncryptedElementSignature></data>`,
    encryptedFiles: Object.fromEntries(Object.entries(encryptedFiles).map(([key, value]) => [key, forge.util.encode64(value)])),
    files: Object.fromEntries(files.map((file) => [file.name, forge.util.encode64(file.content)])),
    xml,
  }
}

// Looks for a key whose seed holds 0xff at `position`, and nowhere else among the first bytes
function findKey(position) {
  for (;;) {
    const symmetricKey = forge.random.getBytesSync(32)
    const seed = md5('uuid:5f0c9d1e-3b1c-4a52-9c11-0f6a4b7d2e10', symmetricKey).getBytes()
    const overflows = [0, 1, 2, 3].filter((index) => seed.charCodeAt(index) === 0xff)
    if (position === null ? overflows.length === 0 : overflows.length === 1 && overflows[0] === position) {
      return symmetricKey
    }
  }
}

const photo = (seed) => Array.from({ length: 100 }, (_, i) => String.fromCharCode((i * seed) % 256)).join('')
const files = [
  { name: 'photo-1.jpg', content: photo(7) },
  { name: 'photo-2.jpg', content: photo(11) },
]
const xml = '<aFormUid id="aFormUid"><name>Ada</name></aFormUid>'
const accentedXml = '<aFormUid id="aFormUid"><name>Zoé, été, Ωμέγα, 日本語 and 👍</name></aFormUid>'

console.log(
  JSON.stringify(
    [
      { name: 'current', xml: accentedXml, files, SeedClass: Seed, isHashUtf8: true, symmetricKey: findKey(1) },
      { name: 'overflow in the second photo', xml, files, SeedClass: OverflowSeed, isHashUtf8: true, symmetricKey: findKey(1) },
      { name: 'overflow in the data', xml, files, SeedClass: OverflowSeed, isHashUtf8: true, symmetricKey: findKey(2) },
      { name: 'signature without UTF-8', xml: accentedXml, files, SeedClass: OverflowSeed, isHashUtf8: false, symmetricKey: findKey(null) },
      { name: 'overflow and signature without UTF-8', xml: accentedXml, files, SeedClass: OverflowSeed, isHashUtf8: false, symmetricKey: findKey(2) },
    ].map(encryptRecord),
    null,
    2,
  ),
)
