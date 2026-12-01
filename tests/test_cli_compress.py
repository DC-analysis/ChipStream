import h5py
import numpy as np
import pytest

from dcnum import read

from helper_methods import retrieve_data

pytest.importorskip("click")

from chipstream.cli import cli_compress, cli_main  # noqa: E402


def get_dcn_file(cli_runner, tmp_path):
    """Return a chipstream-cli output file and its input file"""
    path_in = retrieve_data(
        "fmt-hdf5_cytoshot_full-features_legacy_allev_2023.zip")
    path_raw = tmp_path / "raw.rtdc"
    path_in.rename(path_raw)
    path_dcn = tmp_path / "raw_dcn.rtdc"
    result = cli_runner.invoke(cli_main.chipstream_cli,
                               [str(path_raw), str(path_dcn), "-s", "thresh"])
    assert result.exit_code == 0, result.output
    return path_raw, path_dcn


@pytest.mark.parametrize("crop", [True, False])
def test_cli_compress(cli_runner, tmp_path, crop):
    path_raw, path_dcn = get_dcn_file(cli_runner, tmp_path)
    args = [str(path_dcn)]
    if crop:
        args.append("--crop-event-images")
    result = cli_runner.invoke(cli_compress.chipstream_compress, args)
    assert result.exit_code == 0, result.output
    assert "Compression 100% (done)" in result.output
    path_out = tmp_path / "raw_dcn_compressed.rtdc"
    with read.HDF5Data(path_dcn) as hd:
        image = hd.image[:]
        mask = hd.mask[:]
        deform = hd["deform"][:]
    # The output file does not need the raw data
    path_raw.unlink()
    with read.HDF5Data(path_out) as ho:
        assert ho.is_chopped("image") == crop
        assert np.array_equal(ho["deform"][:], deform)
        assert np.array_equal(ho.mask[:], mask)
        if crop:
            assert np.array_equal(ho.image[:][mask], image[mask])
        else:
            assert np.array_equal(ho.image[:], image)


def test_cli_compress_basin(cli_runner, tmp_path):
    """The raw data file was moved"""
    path_raw, path_dcn = get_dcn_file(cli_runner, tmp_path)
    moved = tmp_path / "moved"
    moved.mkdir()
    path_moved = moved / path_raw.name
    path_raw.rename(path_moved)
    path_out = tmp_path / "out.rtdc"
    result = cli_runner.invoke(cli_compress.chipstream_compress,
                               [str(path_dcn), str(path_out)])
    assert result.exit_code == 1
    assert "No image data found" in result.output
    assert not path_out.exists()

    result = cli_runner.invoke(cli_compress.chipstream_compress,
                               [str(path_dcn), str(path_out),
                                "-b", str(path_moved),
                                "--crop-event-images",
                                "--crop-method", "box",
                                # higher than the zstd-5 of the input
                                # (otherwise the data are copied)
                                "-c", "zstd-9",
                                "--num-cpus", "2",
                                ])
    assert result.exit_code == 0, result.output
    with h5py.File(path_out) as h5:
        assert "image" in h5["basin_events"]
        assert h5["events/deform"]._filters["32015"][0] == 9


def test_cli_compress_errors(cli_runner, tmp_path):
    path_raw, path_dcn = get_dcn_file(cli_runner, tmp_path)
    compress = cli_compress.chipstream_compress
    # invalid compression
    result = cli_runner.invoke(compress, [str(path_dcn), "-c", "zstd-10"])
    assert result.exit_code == 2
    assert "Invalid compression 'zstd-10'" in result.output
    # cropping raw data
    path_raw_only = tmp_path / "raw_only.rtdc"
    with h5py.File(path_raw) as h5, h5py.File(path_raw_only, "w") as hr:
        hr.attrs.update(h5.attrs)
        for feat in ["image", "frame", "time"]:
            h5.copy(h5[f"events/{feat}"], hr.require_group("events"))
    result = cli_runner.invoke(compress, [str(path_raw_only),
                                          "--crop-event-images"])
    assert result.exit_code == 1
    assert "Cropping event images requires" in result.output
    # directory without recursion
    result = cli_runner.invoke(compress, [str(tmp_path)])
    assert result.exit_code == 1
    assert "Did you forget to specify the `--recursive` flag" in result.output
    # file with recursion
    result = cli_runner.invoke(compress, [str(path_dcn), "-r"])
    assert result.exit_code == 1
    assert "PATH_IN must be a directory in recursive mode" in result.output
    # output path is a directory
    result = cli_runner.invoke(compress, [str(path_dcn), str(tmp_path)])
    assert result.exit_code == 1
    assert "PATH_OUT must be a path to a file" in result.output
    # output file exists
    path_out = tmp_path / "out.rtdc"
    path_out.touch()
    result = cli_runner.invoke(compress, [str(path_dcn), str(path_out)])
    assert result.exit_code == 1
    assert "exists" in result.output
    # suffix is added
    result = cli_runner.invoke(compress, [str(path_dcn),
                                          str(tmp_path / "out2")])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "out2.rtdc").exists()


def test_cli_compress_recursive(cli_runner, tmp_path):
    path_raw, path_dcn = get_dcn_file(cli_runner, tmp_path)
    sub = tmp_path / "sub"
    sub.mkdir()
    # a file without image data (fails)
    path_bad = sub / "bad.rtdc"
    with h5py.File(path_dcn) as h5, h5py.File(path_bad, "w") as hb:
        hb.attrs.update(h5.attrs)
        h5.copy(h5["events/deform"], hb.require_group("events"))
    # a file with existing output (skipped)
    path_done = sub / "done.rtdc"
    path_done.write_bytes(path_raw.read_bytes())
    path_target = tmp_path.parent / (tmp_path.name + "_target")
    (path_target / "sub").mkdir(parents=True)
    (path_target / "sub" / "done_compressed.rtdc").touch()

    result = cli_runner.invoke(cli_compress.chipstream_compress,
                               [str(tmp_path), str(path_target), "-r"])
    assert result.exit_code == 1
    assert "Skipped 1 file(s) with existing output" in result.output
    assert "Could not compress 1 file(s)" in result.output
    assert str(path_bad) in result.output
    assert (path_target / "raw_compressed.rtdc").exists()
    assert (path_target / "raw_dcn_compressed.rtdc").exists()
    assert not (path_target / "sub" / "bad_compressed.rtdc").exists()

    # compressed files are not compressed again, output files are
    # written next to the input files
    (path_target / "sub" / "done_compressed.rtdc").unlink()
    (path_target / "extra.rtdc").write_bytes(path_raw.read_bytes())
    result = cli_runner.invoke(cli_compress.chipstream_compress,
                               [str(path_target), "-r"])
    assert result.exit_code == 0, result.output
    assert not list(path_target.glob("*_compressed_compressed.rtdc"))
    assert (path_target / "extra_compressed.rtdc").exists()


def test_cli_compress_unexpected_error(cli_runner, tmp_path, monkeypatch):
    def compress_error(**kwargs):
        raise RuntimeError("Something unexpected!")

    monkeypatch.setattr(cli_compress, "compress", compress_error)
    path_raw, _ = get_dcn_file(cli_runner, tmp_path)
    result = cli_runner.invoke(cli_compress.chipstream_compress,
                               [str(path_raw)])
    assert result.exit_code == 1
    assert "RuntimeError: Something unexpected!" in result.output
