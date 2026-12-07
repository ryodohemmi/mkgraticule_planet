//! Protocol MKGRAY01. All scalars are little endian. Return nearest
//! face indices in input order, with -1 for a miss.
use std::{
    env,
    fs::File,
    io::{self, BufReader, BufWriter, Read, Write},
    thread,
};

type Vec3 = [f64; 3];
struct Triangle {
    vertices: [Vec3; 3],
    index: i64,
}

#[derive(Clone, Copy)]
struct Hit {
    distance: f64,
    face: i64,
}

const MISS: Hit = Hit {
    distance: f64::INFINITY,
    face: -1,
};
fn sub(a: Vec3, b: Vec3) -> Vec3 {
    [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}
fn dot(a: Vec3, b: Vec3) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}
fn cross(a: Vec3, b: Vec3) -> Vec3 {
    [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]
}

struct Node {
    lo: Vec3,
    hi: Vec3,
    children: Option<Box<[Node; 2]>>,
    start: usize,
    end: usize,
}

impl Node {
    fn build(tris: &mut [Triangle], start: usize) -> Self {
        let mut lo = [f64::INFINITY; 3];
        let mut hi = [f64::NEG_INFINITY; 3];
        for v in tris.iter().flat_map(|tri| &tri.vertices) {
            for k in 0..3 {
                lo[k] = lo[k].min(v[k]);
                hi[k] = hi[k].max(v[k]);
            }
        }
        let end = start + tris.len();
        let children = if tris.len() <= 8 {
            None
        } else {
            let span = sub(hi, lo);
            let axis = (0..3).max_by(|&a, &b| span[a].total_cmp(&span[b])).unwrap();
            let center = |tri: &Triangle| tri.vertices.iter().map(|v| v[axis]).sum::<f64>();
            let middle = tris.len() / 2;
            tris.select_nth_unstable_by(middle, |a, b| center(a).total_cmp(&center(b)));
            let (left, right) = tris.split_at_mut(middle);
            Some(Box::new([
                Self::build(left, start),
                Self::build(right, start + middle),
            ]))
        };
        Self {
            lo,
            hi,
            children,
            start,
            end,
        }
    }

    fn hit(&self, tris: &[Triangle], o: Vec3, d: Vec3, closest: &mut Hit) {
        let mut near: f64 = 0.;
        let mut far = closest.distance;
        for k in 0..3 {
            let pad = 16. * f64::EPSILON * (o[k].abs() + self.lo[k].abs() + self.hi[k].abs());
            let (low, high) = (self.lo[k] - pad, self.hi[k] + pad);
            if d[k] == 0. {
                if o[k] < low || o[k] > high {
                    return;
                }
            } else {
                let (a, b) = ((low - o[k]) / d[k], (high - o[k]) / d[k]);
                near = near.max(a.min(b));
                far = far.min(a.max(b));
                if near > far {
                    return;
                }
            }
        }
        if let Some(nodes) = &self.children {
            for child in nodes.iter() {
                child.hit(tris, o, d, closest);
            }
        } else {
            for tri in &tris[self.start..self.end] {
                let e1 = sub(tri.vertices[1], tri.vertices[0]);
                let e2 = sub(tri.vertices[2], tri.vertices[0]);
                let p = cross(d, e2);
                let det = dot(e1, p);
                if det.abs() <= 8. * f64::EPSILON * (dot(e1, e1) * dot(p, p)).sqrt() {
                    continue;
                }
                let s = sub(o, tri.vertices[0]);
                let q = cross(s, e1);
                let u = dot(s, p) / det;
                let v = dot(d, q) / det;
                let t = dot(e2, q) / det;
                let slack = 32. * f64::EPSILON;
                if u >= -slack
                    && v >= -slack
                    && u + v <= 1. + slack
                    && t >= 0.
                    && t < closest.distance
                {
                    *closest = Hit {
                        distance: t,
                        face: tri.index,
                    };
                }
            }
        }
    }
}
fn word(r: &mut impl Read) -> io::Result<[u8; 8]> {
    let mut buf = [0; 8];
    r.read_exact(&mut buf)?;
    Ok(buf)
}
fn vector(r: &mut impl Read) -> io::Result<Vec3> {
    Ok([
        f64::from_le_bytes(word(r)?),
        f64::from_le_bytes(word(r)?),
        f64::from_le_bytes(word(r)?),
    ])
}
fn invalid(msg: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, msg)
}
fn compute(args: &[String]) -> io::Result<()> {
    if args.len() != 3 {
        return Err(invalid("expected input output"));
    }
    let mut r = BufReader::new(File::open(&args[1])?);
    if &word(&mut r)? != b"MKGRAY01" {
        return Err(invalid("unsupported protocol"));
    }
    let n = u64::from_le_bytes(word(&mut r)?) as usize;
    let rays = u64::from_le_bytes(word(&mut r)?) as usize;
    let batch = u64::from_le_bytes(word(&mut r)?) as usize;
    let expected = n
        .checked_mul(72)
        .and_then(|v| v.checked_add(rays.checked_mul(48)?))
        .and_then(|v| v.checked_add(32));
    if n == 0 || batch == 0 || expected != Some(r.get_ref().metadata()?.len() as usize) {
        return Err(invalid("invalid input dimensions"));
    }
    let mut tris = Vec::with_capacity(n);
    for index in 0..n {
        tris.push(Triangle {
            vertices: [vector(&mut r)?, vector(&mut r)?, vector(&mut r)?],
            index: index as i64,
        });
    }
    let root = Node::build(&mut tris, 0);
    let threads = match env::var("MKGRATICULE_RUST_THREADS") {
        Ok(v) => v
            .parse::<usize>()
            .ok()
            .filter(|n| *n > 0)
            .ok_or_else(|| invalid("invalid MKGRATICULE_RUST_THREADS"))?,
        Err(_) => thread::available_parallelism()?.get(),
    };
    let mut out = BufWriter::new(File::create(&args[2])?);
    out.write_all(b"MKGRAY01")?;
    out.write_all(&(threads as u64).to_le_bytes())?;
    let mut remaining = rays;
    while remaining > 0 {
        let count = remaining.min(batch);
        let mut inputs = Vec::with_capacity(count);
        for _ in 0..count {
            inputs.push((vector(&mut r)?, vector(&mut r)?))
        }
        let mut hits = vec![MISS; count];
        let chunk = count.div_ceil(threads);
        thread::scope(|scope| {
            for (segment, distances) in inputs.chunks(chunk).zip(hits.chunks_mut(chunk)) {
                let (tree, mesh) = (&root, &tris);
                scope.spawn(move || {
                    for (&(o, d), t) in segment.iter().zip(distances) {
                        tree.hit(mesh, o, d, t)
                    }
                });
            }
        });
        for hit in hits {
            out.write_all(&hit.face.to_le_bytes())?;
        }
        remaining -= count;
    }
    out.flush()
}
fn main() -> io::Result<()> {
    let args: Vec<_> = env::args().collect();
    if args.get(1).map(String::as_str) == Some("--version") {
        println!("mkgraticule-ray {} MKGRAY01", env!("CARGO_PKG_VERSION"));
        return Ok(());
    }
    compute(&args)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn nearest_including_edges_and_misses() {
        let mut tris = vec![
            Triangle {
                index: 0,
                vertices: [[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]],
            },
            Triangle {
                index: 1,
                vertices: [[0., 0., 1.], [1., 0., 1.], [0., 1., 1.]],
            },
        ];
        let tree = Node::build(&mut tris, 0);
        for (x, expected) in [(0., 1.), (0.25, 1.), (2., f64::INFINITY)] {
            let mut t = MISS;
            tree.hit(&tris, [x, 0., 2.], [0., 0., -1.], &mut t);
            assert_eq!(t.distance, expected);
            assert_eq!(t.face, if expected.is_finite() { 1 } else { -1 });
        }
    }
}
