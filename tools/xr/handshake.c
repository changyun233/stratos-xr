#include <winsock2.h>
#include <windows.h>
#include <stdio.h>
#include <string.h>
int main()
{
    FILE *log = fopen("C:\\stratos-xr\\vr\\packet.txt", "w");
    if (!log)
        return 4;
    setvbuf(log, NULL, _IONBF, 0);
    WSADATA info;
    if (WSAStartup(MAKEWORD(2, 2), &info))
        return 1;
    SOCKET fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    struct sockaddr_in peer = {0};
    peer.sin_family = AF_INET;
    peer.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    peer.sin_port = htons(7873);
    int bound = bind(fd, (void *)&peer, sizeof(peer));
    fprintf(log, "bind=%d error=%d\n", bound, WSAGetLastError());
    if (bound)
        return 2;
    DWORD ms = 500;
    int status = setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, (char *)&ms, sizeof(ms));
    if (status)
        return 3;
    peer.sin_port = htons(7278);
    const char *on = "0 0 3 0 0 0", *off = "0 0 0 0 0 0";
    for (int i = 0; i < 5; i++) {
        int n = sendto(fd, on, strlen(on), 0, (void *)&peer, sizeof(peer));
        fprintf(log, "sent=%d error=%d ", n, WSAGetLastError());
        char data[4096];
        int size = recv(fd, data, sizeof(data), 0);
        fprintf(log, "recv=%d error=%d v7=%d\n", size, WSAGetLastError(),
                size >= 68 && !memcmp(data, "WXR\7", 4));
    }
    sendto(fd, off, strlen(off), 0, (void *)&peer, sizeof(peer));
    closesocket(fd);
    WSACleanup();
    fclose(log);
    return 0;
}
