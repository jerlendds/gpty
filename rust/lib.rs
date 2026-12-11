//! Port of captured application aPt/ePt/N$: the synchronous proof-of-work path.
//! Browser getConfig() values are explicit inputs, not simulated Rust globals.
use base64::{Engine, engine::general_purpose::STANDARD};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use serde_json::{Value, value::RawValue};
use std::{collections::HashMap, time::Instant};

const MAX_ATTEMPTS: u32 = 500_000;
const ERROR_PREFIX: &str = "wQ8Lk5FbGpA2NcR9dShT6gYjU7VxZ4D";

/// JS charCodeAt operates on UTF-16 code units, not Unicode scalar values.
fn hash_impl(input: &str) -> String {
    let mut hash = 2_166_136_261_u32;
    for unit in input.encode_utf16() {
        hash = (hash ^ u32::from(unit)).wrapping_mul(16_777_619);
    }
    hash ^= hash >> 16;
    hash = hash.wrapping_mul(2_246_822_507);
    hash ^= hash >> 13;
    hash = hash.wrapping_mul(3_266_489_909);
    hash ^= hash >> 16;
    format!("{hash:08x}")
}

fn number(value: f64) -> String {
    if !value.is_finite() {
        "null".into()
    } else if value == 0.0 {
        // JSON.stringify(-0) === "0".
        "0".into()
    } else {
        ryu_js::Buffer::new().format(value).to_owned()
    }
}

/// Well-formed JSON.stringify string quoting, including lone UTF-16 surrogates.
fn js_string(raw: &str) -> Result<String, String> {
    let mut units = Vec::<u16>::new();
    let mut chars = raw[1..raw.len() - 1].chars();
    while let Some(c) = chars.next() {
        if c != '\\' {
            let mut buffer = [0; 2];
            units.extend_from_slice(c.encode_utf16(&mut buffer));
            continue;
        }
        let escape = chars.next().ok_or("incomplete JSON escape")?;
        let unit = match escape {
            '"' => 34,
            '\\' => 92,
            '/' => 47,
            'b' => 8,
            'f' => 12,
            'n' => 10,
            'r' => 13,
            't' => 9,
            'u' => {
                let hex: String = chars.by_ref().take(4).collect();
                if hex.len() != 4 {
                    return Err("incomplete Unicode escape".into());
                }
                u16::from_str_radix(&hex, 16).map_err(|_| "invalid Unicode escape")?
            }
            _ => return Err("invalid JSON escape".into()),
        };
        units.push(unit);
    }
    let mut output = String::from("\"");
    for value in char::decode_utf16(units) {
        match value {
            Err(e) => output.push_str(&format!("\\u{:04x}", e.unpaired_surrogate())),
            Ok('"') => output.push_str("\\\""),
            Ok('\\') => output.push_str("\\\\"),
            Ok('\u{8}') => output.push_str("\\b"),
            Ok('\u{c}') => output.push_str("\\f"),
            Ok('\n') => output.push_str("\\n"),
            Ok('\r') => output.push_str("\\r"),
            Ok('\t') => output.push_str("\\t"),
            Ok(c) if c < '\u{20}' => output.push_str(&format!("\\u{:04x}", u32::from(c))),
            Ok(c) => output.push(c),
        }
    }
    output.push('"');
    Ok(output)
}

#[derive(Clone)]
struct Config(Vec<String>);
impl Config {
    fn parse(json: &str) -> Result<Self, String> {
        let values: Vec<Box<RawValue>> =
            serde_json::from_str(json).map_err(|_| "config must be a JSON array")?;
        if values.len() != 25 {
            return Err("config must contain exactly 25 browser signal values".into());
        }
        let mut result = Vec::with_capacity(25);
        for value in values {
            let raw = value.get();
            let normalized = if raw.starts_with('"') {
                js_string(raw)?
            } else if matches!(raw, "null" | "true" | "false") {
                raw.to_owned()
            } else {
                // Browser signals are scalar. JS JSON.parse converts numbers to
                // binary64 before JSON.stringify; do not preserve Python bigints.
                let value: f64 = raw
                    .parse()
                    .map_err(|_| "config values must be JSON scalars")?;
                number(value)
            };
            result.push(normalized);
        }
        Ok(Self(result))
    }
    fn json(&self) -> String {
        format!("[{}]", self.0.join(","))
    }
    fn encoded(&self) -> String {
        STANDARD.encode(self.json().as_bytes())
    }
    fn check(
        &mut self,
        seed: &str,
        difficulty: &str,
        nonce: u32,
        elapsed_ms: f64,
    ) -> Option<String> {
        self.0[3] = nonce.to_string();
        // Math.round for nonnegative monotonic elapsed time (ties toward +∞).
        // Avoid floor(x + .5), which rounds some sub-half values incorrectly.
        let floor = elapsed_ms.floor();
        self.0[9] = number(if elapsed_ms - floor < 0.5 {
            floor
        } else {
            floor + 1.0
        });
        let encoded = self.encoded();
        let hash = hash_impl(&format!("{seed}{encoded}"));
        let prefix: Vec<u16> = hash
            .encode_utf16()
            .take(difficulty.encode_utf16().count())
            .collect();
        if prefix <= difficulty.encode_utf16().collect::<Vec<_>>() {
            Some(format!("{encoded}~S"))
        } else {
            None
        }
    }
}

fn elapsed_valid(elapsed_ms: Option<f64>) -> PyResult<()> {
    if elapsed_ms.is_some_and(|x| !x.is_finite() || x < 0.0) {
        Err(PyValueError::new_err(
            "elapsed_ms must be finite and nonnegative",
        ))
    } else {
        Ok(())
    }
}

fn failure() -> String {
    format!("gAAAAAB{ERROR_PREFIX}{}", STANDARD.encode(b"\"e\""))
}

fn solve_impl(
    seed: &str,
    difficulty: &str,
    mut config: Config,
    max_attempts: u32,
    fixed_elapsed: Option<f64>,
    started: Instant,
) -> String {
    for nonce in 0..max_attempts {
        let elapsed = fixed_elapsed.unwrap_or_else(|| started.elapsed().as_secs_f64() * 1000.0);
        if let Some(answer) = config.check(seed, difficulty, nonce, elapsed) {
            return format!("gAAAAAB{answer}");
        }
    }
    failure()
}

#[pyfunction]
fn hash_text(text: &str) -> String {
    hash_impl(text)
}

#[pyfunction]
fn stringify_config(config_json: &str) -> PyResult<String> {
    Ok(Config::parse(config_json)
        .map_err(PyValueError::new_err)?
        .json())
}

#[pyfunction]
fn run_check(
    seed: &str,
    difficulty: &str,
    config_json: &str,
    nonce: u32,
    elapsed_ms: f64,
) -> PyResult<Option<String>> {
    elapsed_valid(Some(elapsed_ms))?;
    Ok(Config::parse(config_json)
        .map_err(PyValueError::new_err)?
        .check(seed, difficulty, nonce, elapsed_ms))
}

#[pyfunction]
#[pyo3(signature = (seed, difficulty, config_json, *, max_attempts=MAX_ATTEMPTS, elapsed_ms=None))]
fn solve(
    py: Python<'_>,
    seed: String,
    difficulty: String,
    config_json: &str,
    max_attempts: u32,
    elapsed_ms: Option<f64>,
) -> PyResult<String> {
    let started = Instant::now();
    elapsed_valid(elapsed_ms)?;
    let config = Config::parse(config_json).map_err(PyValueError::new_err)?;
    // CPU search runs outside the GIL so the TUI and other Python threads run.
    Ok(py.detach(move || {
        solve_impl(
            &seed,
            &difficulty,
            config,
            max_attempts,
            elapsed_ms,
            started,
        )
    }))
}

#[pyfunction]
#[pyo3(signature = (config_json, *, elapsed_ms=0.0))]
fn requirements_token_blocking(config_json: &str, elapsed_ms: f64) -> PyResult<String> {
    elapsed_valid(Some(elapsed_ms))?;
    let mut config = Config::parse(config_json).map_err(PyValueError::new_err)?;
    config.0[3] = "1".into();
    // The blocking requirements path does NOT Math.round this slot.
    config.0[9] = number(elapsed_ms);
    Ok(format!("gAAAAAC{}", config.encoded()))
}

#[pyfunction]
fn verify(seed: &str, difficulty: &str, token: &str) -> bool {
    let Some(encoded) = token
        .strip_prefix("gAAAAAB")
        .and_then(|s| s.strip_suffix("~S"))
    else {
        return false;
    };
    let Ok(bytes) = STANDARD.decode(encoded) else {
        return false;
    };
    let Ok(json) = String::from_utf8(bytes) else {
        return false;
    };
    let Ok(config) = Config::parse(&json) else {
        return false;
    };
    if config.encoded() != encoded {
        return false;
    }
    let hash = hash_impl(&format!("{seed}{encoded}"));
    hash.encode_utf16()
        .take(difficulty.encode_utf16().count())
        .collect::<Vec<_>>()
        <= difficulty.encode_utf16().collect::<Vec<_>>()
}

#[pyclass]
#[derive(Default)]
struct ProofOfWork {
    answers: HashMap<String, String>,
}

#[pymethods]
impl ProofOfWork {
    #[new]
    fn new() -> Self {
        Self::default()
    }

    /// Captured _getAnswer: no proof if not required; cache by seed, including failures.
    #[pyo3(signature = (challenge_json, config_json, *, max_attempts=MAX_ATTEMPTS, elapsed_ms=None))]
    fn get_enforcement_token(
        &mut self,
        py: Python<'_>,
        challenge_json: &str,
        config_json: &str,
        max_attempts: u32,
        elapsed_ms: Option<f64>,
    ) -> PyResult<Option<String>> {
        let challenge: Value = serde_json::from_str(challenge_json)
            .map_err(|_| PyValueError::new_err("invalid challenge JSON"))?;
        let Some(pow) = challenge.get("proofofwork") else {
            return Ok(None);
        };
        if pow.get("required").and_then(Value::as_bool) != Some(true) {
            return Ok(None);
        }
        let (Some(seed), Some(difficulty)) = (
            pow.get("seed").and_then(Value::as_str),
            pow.get("difficulty").and_then(Value::as_str),
        ) else {
            return Ok(None);
        };
        if let Some(answer) = self.answers.get(seed) {
            return Ok(Some(answer.clone()));
        }
        let answer = solve(
            py,
            seed.to_owned(),
            difficulty.to_owned(),
            config_json,
            max_attempts,
            elapsed_ms,
        )?;
        self.answers.insert(seed.to_owned(), answer.clone());
        Ok(Some(answer))
    }
}

#[pymodule]
fn _pow(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(hash_text, m)?)?;
    m.add_function(wrap_pyfunction!(stringify_config, m)?)?;
    m.add_function(wrap_pyfunction!(run_check, m)?)?;
    m.add_function(wrap_pyfunction!(solve, m)?)?;
    m.add_function(wrap_pyfunction!(requirements_token_blocking, m)?)?;
    m.add_function(wrap_pyfunction!(verify, m)?)?;
    m.add_class::<ProofOfWork>()?;
    m.add("MAX_ATTEMPTS", MAX_ATTEMPTS)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn js_numbers_and_strings() {
        assert_eq!(number(-0.0), "0");
        assert_eq!(number(1e20), "100000000000000000000");
        assert_eq!(number(1e21), "1e+21");
        assert_eq!(number(1e-6), "0.000001");
        assert_eq!(number(1e-7), "1e-7");
        assert_eq!(
            js_string(r#""\ud83d\ude00\ud800\n\/""#).unwrap(),
            "\"😀\\ud800\\n/\""
        );
    }
    #[test]
    fn failure_format() {
        assert_eq!(failure(), format!("gAAAAAB{ERROR_PREFIX}ImUi"));
    }
}
