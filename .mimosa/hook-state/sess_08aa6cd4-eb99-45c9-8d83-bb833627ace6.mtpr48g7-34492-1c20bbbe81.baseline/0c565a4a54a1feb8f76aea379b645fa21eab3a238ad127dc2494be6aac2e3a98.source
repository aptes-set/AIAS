package com.sentinel.sentinel_x.utils;

import java.util.Random;


public class CaptchaUtil {


    private static final String CODE =
            "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";


    public static String createCode(){

        StringBuilder builder=new StringBuilder();

        Random random=new Random();


        for(int i=0;i<4;i++){

            int index=random.nextInt(CODE.length());

            builder.append(
                    CODE.charAt(index)
            );
        }


        return builder.toString();
    }

}