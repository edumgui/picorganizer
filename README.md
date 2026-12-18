# Picorganizer

Picorganizer moves your images and videos into a `year/month` (`YYYY/MM`) folder structure based on embedded creation metadata.

### Supported formats

- **Images** (`.jpg`, `.jpeg`, `.tiff`, `.tif`): organized using EXIF `DateTimeOriginal`.
- **Videos** (`.mp4`, `.mov`): organized using the MP4/QuickTime `mvhd` creation timestamp (converted from UTC to local time).

Hidden files (starting with `.`), files missing creation metadata, and files that already exist at the destination are skipped without overwriting.

### Installation

Picorganizer requires [Python 3](https://www.python.org/) to run.

Install the dependencies:

```sh
$ pip install -r requirements.txt
```

### How to use it

```sh
$ python picorganizer/app.py '/path/to/media' '/path/to/destination'
```

On Windows:

```sh
$ python picorganizer/app.py 'C:\Path\To\Media' 'C:\Destination\New Location'
```
