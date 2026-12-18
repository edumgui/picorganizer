import datetime
import os
import os.path
import shutil
import struct
import sys

import piexif

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".tiff", ".tif"}
VIDEO_EXTENSIONS = {".mp4", ".mov"}
MP4_EPOCH = datetime.datetime(1904, 1, 1, tzinfo=datetime.timezone.utc)


def main():
    if len(sys.argv) != 3:
        print("This program needs exactly two args. Please, provide origin and destination folder.")
        sys.exit(1)

    origin = sys.argv[1]
    destination = sys.argv[2]
    if not os.path.isdir(origin):
        print(f"Origin folder does not exist or is not a directory: {origin}")
        sys.exit(1)

    print(f"Moving media from {origin} to {destination}")
    files = get_file_list(origin)
    move_files(files, destination)


def get_file_list(folder):
    """Return sorted regular non-hidden file paths directly inside folder."""
    files = []
    for entry in sorted(os.listdir(folder)):
        if entry.startswith("."):
            continue
        full_path = os.path.join(folder, entry)
        if os.path.isfile(full_path):
            files.append(full_path)
    return files


def get_image_datetime(file_path):
    """Extract DateTimeOriginal from EXIF metadata of an image file."""
    try:
        exif_dict = piexif.load(file_path)
    except (OSError, ValueError, struct.error, piexif.InvalidImageDataError) as exc:
        print(f"Can't read exif data from {file_path}: {exc}")
        return None

    for ifd in ("Exif", "0th", "GPS", "1st"):
        ifd_data = exif_dict.get(ifd, {})
        for tag, value in ifd_data.items():
            tag_info = piexif.TAGS.get(ifd, {}).get(tag)
            if tag_info and tag_info["name"] == "DateTimeOriginal":
                raw = value.decode("utf-8", errors="ignore") if isinstance(value, bytes) else str(value)
                raw = raw.rstrip("\x00").strip()
                try:
                    return datetime.datetime.strptime(raw, "%Y:%m:%d %H:%M:%S")
                except ValueError:
                    print(f"Invalid DateTimeOriginal '{raw}' in {file_path}")
                    return None

    print(f"No DateTimeOriginal exif tag found in {file_path}")
    return None


def _read_box_header(handle, container_end):
    """Read an ISO BMFF / QuickTime box header returning (box_type, payload_offset, box_end)."""
    pos = handle.tell()
    if pos + 8 > container_end:
        return None
    header = handle.read(8)
    if len(header) < 8:
        return None

    box_size, box_type = struct.unpack(">I4s", header)
    header_size = 8

    if box_size == 1:
        if pos + 16 > container_end:
            return None
        ext = handle.read(8)
        if len(ext) < 8:
            return None
        box_size = struct.unpack(">Q", ext)[0]
        header_size = 16
    elif box_size == 0:
        box_size = container_end - pos

    if box_size < header_size:
        return None

    box_end = min(pos + box_size, container_end)
    return box_type, pos + header_size, box_end


def get_video_datetime(file_path):
    """Extract creation timestamp from an MP4/MOV moov/mvhd box in local time."""
    try:
        file_size = os.path.getsize(file_path)
        if file_size < 8:
            print(f"Can't read video metadata from {file_path}: file is empty or too small")
            return None

        with open(file_path, "rb") as handle:
            while handle.tell() + 8 <= file_size:
                box = _read_box_header(handle, file_size)
                if box is None:
                    break
                box_type, payload_start, box_end = box
                if box_type == b"moov":
                    handle.seek(payload_start)
                    while handle.tell() + 8 <= box_end:
                        child = _read_box_header(handle, box_end)
                        if child is None:
                            break
                        child_type, child_payload, child_end = child
                        if child_type == b"mvhd":
                            if child_payload + 4 > child_end:
                                return None
                            version = handle.read(1)[0]
                            handle.read(3)  # flags
                            if version == 0:
                                if child_payload + 8 > child_end:
                                    return None
                                creation_time = struct.unpack(">I", handle.read(4))[0]
                            elif version == 1:
                                if child_payload + 12 > child_end:
                                    return None
                                creation_time = struct.unpack(">Q", handle.read(8))[0]
                            else:
                                return None

                            if creation_time == 0:
                                print(f"No creation time set in {file_path}")
                                return None

                            utc_dt = MP4_EPOCH + datetime.timedelta(seconds=creation_time)
                            return utc_dt.astimezone()
                        handle.seek(child_end)
                    break
                handle.seek(box_end)
    except OSError as exc:
        print(f"Can't read video metadata from {file_path}: {exc}")
        return None

    print(f"No mvhd creation time found in {file_path}")
    return None


def get_media_datetime(file_path):
    """Return the creation datetime for a supported image or video file."""
    extension = os.path.splitext(file_path)[1].lower()
    if extension in IMAGE_EXTENSIONS:
        return get_image_datetime(file_path)
    if extension in VIDEO_EXTENSIONS:
        return get_video_datetime(file_path)
    return None


def ensure_destination_folder(base_folder, media_datetime):
    """Create and return the <base>/<YYYY>/<MM> directory path, or None on error."""
    year_folder = os.path.join(base_folder, str(media_datetime.year))
    month_folder = os.path.join(year_folder, media_datetime.strftime("%m"))

    for target_dir in (year_folder, month_folder):
        if not os.path.exists(target_dir):
            try:
                os.makedirs(target_dir, exist_ok=True)
            except OSError as exc:
                print(f"Creation of the directory {target_dir} failed: {exc}")
                return None
            else:
                print(f"Successfully created the directory {target_dir}")

    return month_folder


def move_files(files, folder):
    supported = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS
    for file_path in files:
        extension = os.path.splitext(file_path)[1].lower()
        if extension not in supported:
            continue

        media_datetime = get_media_datetime(file_path)
        if media_datetime is None:
            continue

        month_folder = ensure_destination_folder(folder, media_datetime)
        if month_folder is None:
            continue

        file_name = os.path.basename(file_path)
        destination_path = os.path.join(month_folder, file_name)
        if os.path.exists(destination_path):
            print(f"Skipping {file_name}: destination already exists at {destination_path}")
            continue

        try:
            shutil.move(file_path, destination_path)
        except OSError as exc:
            print(f"It is not possible to move {file_name}: {exc}")
        else:
            print(f"Successfully moved {file_name}")


if __name__ == "__main__":
    main()