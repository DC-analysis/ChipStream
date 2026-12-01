import multiprocessing as mp
import pathlib
import sys
import traceback

import click
from dcnum.common import cpu_count
from dcnum.write import compress, get_compression_kwargs

from .._version import version


#: Suffix of the output files
SUFFIX_COMPRESSED = "_compressed.rtdc"


def check_compression(ctx, param, value):
    """Make sure the compression setting is valid"""
    try:
        get_compression_kwargs(value)
    except ValueError:
        raise click.BadParameter(
            f"Invalid compression '{value}', expected 'none' or one of "
            f"'zstd-1' to 'zstd-9'.", ctx=ctx, param=param)
    return value


@click.command(name="chipstream-compress",
               help="""
Lossless compression of deformability cytometry data.

Write a compressed copy of an .rtdc file. All features of the input file,
including the features in its file basins (e.g. the image data of the
raw measurement file referred to by a "_dcn.rtdc" file), are written
to the output file.

If ``PATH_OUT`` is not specified, then the data are written to a new file
with the suffix "_compressed.rtdc". In recursive mode (``-r``), a target
directory may be specified.

With ``--crop-event-images``, only the image data around the events
are stored, which reduces the file size substantially. The image data
outside the events are replaced by the background image. This requires
the features "mask", "image_bg", "size_x", "size_y", and "frame", i.e.
the data must have been processed with chipstream before.


Examples:

Compress the output file of chipstream-cli and crop the event images::

 chipstream-compress --crop-event-images M001_data_dcn.rtdc

Specify the location of the raw data file (if it was moved)::

 chipstream-compress -b raw/M001_data.rtdc M001_data_dcn.rtdc

Recursively compress all .rtdc files in a directory::

 chipstream-compress --recursive directory_name

""")
@click.argument("path_in",
                type=click.Path(exists=True,
                                dir_okay=True,
                                resolve_path=True,
                                path_type=pathlib.Path))
@click.argument("path_out",
                required=False,
                type=click.Path(dir_okay=True,
                                writable=True,
                                resolve_path=True,
                                path_type=pathlib.Path),
                )
@click.option("--crop-event-images", is_flag=True,
              help="Only store the image data around the events "
                   "(the image data are stored in the same format as "
                   "with `dclab-compress --crop-event-images`).")
@click.option("--crop-method",
              type=click.Choice(["dilation", "box"], case_sensitive=False),
              default="dilation", show_default=True,
              help="How the event images are cropped: 'dilation' only "
                   "keeps the pixels close to the event mask, 'box' keeps "
                   "the bounding box of the event (both with a padding "
                   "of 1.5 µm).")
@click.option("-b", "--basin", "basin_paths",
              multiple=True,
              type=click.Path(exists=True,
                              dir_okay=False,
                              resolve_path=True,
                              path_type=pathlib.Path),
              help="Location of a file basin of the input file. This is "
                   "only required if the basin file (e.g. the raw data "
                   "file) cannot be found, e.g. because it was moved. "
                   "Can be specified multiple times.")
@click.option("-c", "--compression", type=str, default="zstd-5",
              show_default=True, callback=check_compression,
              help="Data compression algorithm and level, either 'none' or "
                   "one of 'zstd-1' to 'zstd-9'. Decrease compression level "
                   "when the CPU is too slow, increase it when this disk "
                   "is too slow. Features that are already compressed "
                   "with the same or a higher level are copied.")
@click.option("-r", "--recursive", is_flag=True,
              help="Recurse into subdirectories.")
@click.option("--num-cpus",
              type=click.IntRange(min=1,
                                  max=cpu_count(),
                                  clamp=True),
              help="Number of processes to create."
              )
@click.version_option(version)
def chipstream_compress(
    path_in,
    path_out=None,
    crop_event_images=False,
    crop_method="dilation",
    basin_paths=(),
    compression="zstd-5",
    recursive=False,
    num_cpus=None,
):
    mp.freeze_support()

    compress_kwargs = {
        "crop_event_images": crop_event_images,
        "crop_method": crop_method.lower(),
        "basin_paths": list(basin_paths),
        "compression": compression,
        "num_procs": num_cpus or cpu_count(),
    }

    if recursive and not path_in.is_dir():
        click.secho(f"PATH_IN must be a directory in recursive mode, but "
                    f"'{path_in}' is a file. Omit the `--recursive` flag "
                    f"to compress a single file.", fg="red")
        exit_code = 1
    elif recursive:
        failed = []  # files that could not be compressed
        skipped = []  # files for which the output file already exists
        for pi in sorted(path_in.rglob("*.rtdc")):
            if pi.name.endswith(SUFFIX_COMPRESSED):
                continue
            if path_out is not None:
                poi = path_out / pi.relative_to(path_in)
            else:
                poi = pi
            po = poi.with_name(poi.stem + SUFFIX_COMPRESSED)
            if po.exists():
                # Skip files that have already been compressed, so a
                # batch can be resumed. dcnum only creates the output
                # file once the compression completed successfully.
                click.secho(f"\nSkipping {pi}, because the output file "
                            f"'{po}' exists", fg="yellow")
                skipped.append(pi)
                continue
            click.secho(f"\nCompressing {pi}")
            if not compress_dataset(path_in=pi,
                                    path_out=po,
                                    **compress_kwargs):
                failed.append(pi)
        if skipped:
            click.secho(f"\nSkipped {len(skipped)} file(s) with existing "
                        f"output", fg="yellow")
        if failed:
            click.secho(f"\nCould not compress {len(failed)} file(s):",
                        fg="red")
            for pf in failed:
                click.secho(f" - {pf}", fg="red")
        exit_code = int(bool(failed))
    elif path_in.is_dir():
        click.secho(f"PATH_IN must be a file, but '{path_in}' "
                    f"is a directory. Did you forget to specify "
                    f"the `--recursive` flag?", fg="red")
        exit_code = 1
    elif path_out and path_out.is_dir():
        click.secho(f"PATH_OUT must be a path to a file, but "
                    f"'{path_out}' is a directory", fg="red")
        exit_code = 1
    else:
        if path_out is None:
            path_out = path_in.with_name(path_in.stem + SUFFIX_COMPRESSED)
        elif path_out.suffix != ".rtdc":
            path_out = path_out.with_name(path_out.name + ".rtdc")
        if path_out.exists():
            click.secho(f"The output file '{path_out}' exists", fg="red")
            exit_code = 1
        else:
            exit_code = int(not compress_dataset(path_in=path_in,
                                                 path_out=path_out,
                                                 **compress_kwargs))
    if exit_code:
        click.secho("Encountered problems during compression", fg="red")
    sys.exit(exit_code)


def compress_dataset(path_in: pathlib.Path,
                     path_out: pathlib.Path,
                     **kwargs) -> bool:
    """Compress a single file, return whether this was successful"""
    def progress(fraction):
        # never show 100%
        print(f"Compression {fraction * 0.99:.0%}", end="\r", flush=True)

    path_out.parent.mkdir(parents=True, exist_ok=True)
    try:
        compress(path_in=path_in,
                 path_out=path_out,
                 progress_callback=progress,
                 **kwargs)
    except (FileExistsError, ValueError) as e:
        # e.g. no image data, missing features for cropping
        click.secho(f"\nCould not compress {path_in}: {e}", fg="red")
        return False
    except Exception:
        click.secho(f"\nCould not compress {path_in}:\n"
                    f"{traceback.format_exc()}", fg="red")
        return False
    print("Compression 100% (done)     ")
    return True
