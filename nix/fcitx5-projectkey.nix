{
  lib,
  stdenv,
  fetchFromGitHub,
  fetchurl,
  cmake,
  ninja,
  pkg-config,
  python3,
  wayland-scanner,
  qt6,
  wrapGAppsHook4,
  fcitx5,
  libxcb,
  cairo,
  pango,
  wayland,
  libsecret,
  openssl,
  libadwaita,
  libsoup_3,
  json-glib,
  glib-networking,
  libpulseaudio,
  alsa-lib,
}:

let
  version = "0.21.2";

  mcbopomofo = fetchFromGitHub rec {
    name = "mcbopomofo-${rev}";
    owner = "openvanilla";
    repo = "McBopomofo";
    rev = "154a5537b6e22cafc057d2f3b00674662d261b5c";
    sha256 = "00x2229ibckm2rm7znjl5fnmjivc2i8cg7nmip343fcx6ndwwcfd";
  };

  llama = fetchFromGitHub rec {
    name = "llama.cpp-${rev}";
    owner = "ggml-org";
    repo = "llama.cpp";
    rev = "b12283";
    sha256 = "0gz7mbxwl1l47c7vad6ci6wbsiagqw2ar6w71nskgpsyh1mflda5";
  };

  modelsDate = "2026-12-18";

  release =
    tag: name: sha256:
    fetchurl {
      url = "https://github.com/KoukeNeko/Project-Key/releases/download/${tag}/${name}";
      inherit sha256;
    };

  trained = {
    "data.txt" = release "models-${modelsDate}" "data.txt" "a0487afe850eb3bfa913230ef9b6bba76e8d976707aec8fc96609fc70c0e446d";
    "bigram.bin" = release "models-${modelsDate}" "bigram.bin" "496cd8731d33bfb99479d5e64eb7769611a9f4bf6148612d8b7e6f101b3a148e";
    "chars.bin" = release "models-${modelsDate}" "chars.bin" "b36c6bb8163e847b32a9c1705d71b59cc050a4029911730b905a0687ee61564d";
    "sentence.bin" = release "models-${modelsDate}" "sentence.bin" "d5f560a0dc4db9446e00eddde499bc20a01afcb0e7645d87f8fc4ca164444010";
    "japanese.txt" = release "japanese-2026-12-07" "japanese.txt" "128b9181ce682fcce155f120f527805c91945b88959ecbf022dcd4c26d31291f";
    "japanese-bigram.bin" = release "japanese-2026-12-07" "japanese-bigram.bin" "3afae7e7048dbcf53ee056968564a0a52b6be3710044d7cd6d92af43a0e1d96d";
    "japanese-readings.tsv" = release "japanese-2026-12-07" "japanese-readings.tsv" "3b05d32e261cdd349fe483a0fd0ca2f8132718e287f51718589b06c74fa83e45";
    "JAPANESE-NOTICE.txt" = release "japanese-2026-12-07" "JAPANESE-NOTICE.txt" "0a4b5a85005984eb39e2d06a8e83e0b386621c4deffe7395c81d4fb18ab63da2";
  };

  audioLibs = lib.makeLibraryPath [
    libpulseaudio
    alsa-lib
  ];
in
stdenv.mkDerivation {
  pname = "fcitx5-projectkey";
  inherit version;

  src = fetchFromGitHub {
    name = "project-key-${version}";
    owner = "KoukeNeko";
    repo = "Project-Key";
    rev = "v${version}";
    sha256 = "052rbfsj1wjnlmcjm9i6bw0d2ddnc9dg2yy28fz39l494r2q0afa";
  };

  nativeBuildInputs = [
    cmake
    ninja
    pkg-config
    python3
    wayland-scanner
    qt6.wrapQtAppsHook
    wrapGAppsHook4
  ];

  buildInputs = [
    fcitx5
    libxcb
    cairo
    pango
    wayland
    qt6.qtbase
    libsecret
    openssl
    libadwaita
    libsoup_3
    json-glib
    glib-networking
  ];

  postPatch = ''
    requirePin() {
      grep -qxF -- "$1" "$2" || {
        echo "$2 of Project Key ${version} does not have the pinned $1" >&2
        exit 1
      }
    }
    requirePin ${mcbopomofo.rev} MCBOPOMOFO_COMMIT
    requirePin ${llama.rev} LLAMA_RELEASE
    requirePin TAG=models-${modelsDate} tools/bigram-trainer/fetch-models.sh

    cp -r ${mcbopomofo} mcbopomofo
    cp -r ${llama} llama.cpp
    chmod -R u+w mcbopomofo llama.cpp
    make -C mcbopomofo/Source/Data data.txt associated-phrases-v2.txt

    mkdir -p tools/bigram-trainer/.cache
    ${lib.concatStrings (
      lib.mapAttrsToList (name: file: ''
        cp ${file} tools/bigram-trainer/.cache/${name}
      '') trained
    )}
    (cd tools/bigram-trainer/.cache && cat ../models.sha256 ../japanese.sha256 | sha256sum -c -)
    echo ${modelsDate} > tools/bigram-trainer/.cache/models-version.txt
  '';

  preConfigure = ''
    cmakeFlagsArray+=(
      "-DMCBOPOMOFO=$PWD/mcbopomofo"
      "-DPROJECTKEY_LLAMA=$PWD/llama.cpp"
    )
  '';

  cmakeDir = "../platforms/linux";

  cmakeFlags = [
    "-DPROJECTKEY_QT=6"
    "-DREQUIRE_MODELS=ON"
  ];

  doCheck = true;
  checkPhase = ''
    runHook preCheck
    ./ComposerTest ../mcbopomofo/Source/Data/data.txt
    ./ControllerTest ../mcbopomofo/Source/Data/data.txt
    runHook postCheck
  '';

  dontWrapGApps = true;
  preFixup = ''
    qtWrapperArgs+=("''${gappsWrapperArgs[@]}")
  '';

  postFixup = ''
    for file in $out/lib/fcitx5/projectkey.so \
                $out/bin/.projectkey-settings-gtk-wrapped \
                $out/bin/.projectkey-settings-qt-wrapped; do
      patchelf --add-rpath ${audioLibs} "$file"
    done
  '';

  meta = {
    description = "Project Key (Zhuyin, Pinyin and Japanese) input method for Fcitx5";
    homepage = "https://github.com/KoukeNeko/Project-Key";
    platforms = [ "x86_64-linux" ];
  };
}
