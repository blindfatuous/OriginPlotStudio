use origin_studio_core::{cycles, measurement, nda, nyquist, table};
use serde_json::json;

#[test]
fn cv_avoids_partial_tail_and_reused_cycle_ids() {
    let v = vec![0., 0.5, 1., 0.5, 0., 0.5, 1., 0.5, 0., 0.5, 1.];
    assert_eq!(cycles::cv(v, Default::default()).unwrap(), 4..9);
    let scan = cycles::Scan {
        cycles: Some(vec![json!(1), json!(2), json!(1)]),
        ..Default::default()
    };
    assert!(
        cycles::cv(vec![0., 1., 0.], scan)
            .unwrap_err()
            .contains("不连续")
    );
}

#[test]
fn gcd_returns_measured_branches() {
    let voltage = [0., 0.4, 1., 0.7, 0.25, 0., 0.5, 1., 0.8, 0.4, 0., 0.2];
    let time: Vec<_> = (0..voltage.len()).map(|n| n as f64).collect();
    assert_eq!(
        cycles::gcd(&time, &voltage, None, Default::default(), false).unwrap(),
        5..11
    );
    assert_eq!(
        cycles::gcd(&time, &voltage, None, Default::default(), true).unwrap(),
        8..11
    );
}

#[test]
fn extreme_point_preview_keeps_acquisition_order() {
    let mut x: Vec<f64> = (0..10_000).map(|n| n as f64).collect();
    x[5001] = -9000.;
    let mut y = vec![1.; x.len()];
    y[99] = 1234.;
    let selected = measurement::preview(&x, &y, 1500).unwrap();
    assert!(selected.len() <= 1500);
    assert!(selected.contains(&99) && selected.contains(&5001));
    assert!(selected.windows(2).all(|w| w[0] < w[1]));
}

#[test]
fn xrd_and_eis_reject_wrong_axes_and_keep_measured_signs() {
    assert!(measurement::xrd(&[5., 4.], vec![9., 3.], true).is_err());
    let result = measurement::xrd(&[4., 5.], vec![9., 3.], true).unwrap();
    assert_eq!(result, (vec![1., 1. / 3.], 9.));
    let result =
        measurement::impedance(vec![1., 2.], vec![1., -2.], 0.001, 0.001, false, None, None)
            .unwrap();
    assert_eq!(result.x, vec![0.001, 0.002]);
    assert_eq!(result.y, vec![-0.001, 0.002]);
    assert_eq!(result.negative_branch_points, 1);
    let axes = nyquist::equal_scale(&result.x, &result.y, 1.5, true).unwrap();
    assert!(((axes.x[1] - axes.x[0]) / (axes.y[1] - axes.y[0]) - 1.5).abs() < 1e-10);
}

#[test]
fn instrument_rows_preserve_sample_spelling_and_positions() {
    let names = vec!["Sample".into(), "X".into(), "Y".into()];
    let lines = vec![
        "\"001, control\",1,2D0".into(),
        "".into(),
        "0002,2,3".into(),
    ];
    let table = table::read(lines, 15, ",", &names, vec![1, 2]).unwrap();
    assert_eq!(table.source_rows, vec![15, 17]);
    assert_eq!(
        table.rows[0],
        vec![json!("001, control"), json!(1.0), json!(2.0)]
    );
    assert_eq!(table.rows[1][0], json!("0002"));
    assert!(
        table::read(vec!["001,broken,4".into()], 9, ",", &names, vec![1, 2])
            .unwrap_err()
            .contains("第 9 行")
    );
}

#[test]
fn rejects_bad_neware_record_bounds() {
    let mut record = vec![0; 160];
    record[..6].copy_from_slice(b"NEWARE");
    record[14] = 29;
    record[64..68].copy_from_slice(&u32::MAX.to_le_bytes());
    record[68..72].copy_from_slice(&86_u32.to_le_bytes());
    assert!(nda::parse(&record).is_err());
}
