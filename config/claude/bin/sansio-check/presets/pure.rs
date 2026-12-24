use rand::rngs::StdRng;
use rand::SeedableRng;
use std::io::Cursor;
use std::path::Path;

const TABLE: [u8; 3] = [2, 3, 5];

pub fn deterministic() {
    let bytes = Cursor::new(TABLE);
    assert_eq!(bytes.into_inner(), TABLE);
    let path = Path::new("fixtures").join("table");
    assert!(path.ends_with("table"));
    let _rng = StdRng::seed_from_u64(7);
}
