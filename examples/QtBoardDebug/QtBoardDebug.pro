QT += widgets network serialport
CONFIG += c++11
macx: QMAKE_LIBS_OPENGL = -framework OpenGL
TEMPLATE = app
TARGET = QtBoardDebug
SOURCES += main.cpp
OTHER_FILES += board_agent.c README.md
