using UdonSharp;
using UnityEngine;
using VRC.SDKBase;

[UdonBehaviourSyncMode(BehaviourSyncMode.None)]
public class SS13FloorPortal : UdonSharpBehaviour
{
    public Transform destination;
    public bool automatic;

    public override void Interact()
    {
        Travel();
    }

    public override void OnPlayerTriggerEnter(VRCPlayerApi player)
    {
        if (automatic && Utilities.IsValid(player) && player.isLocal)
            Travel();
    }

    private void Travel()
    {
        VRCPlayerApi player = Networking.LocalPlayer;
        if (!Utilities.IsValid(player) || destination == null) return;
        player.SetVelocity(Vector3.zero);
        player.TeleportTo(destination.position, destination.rotation);
    }
}
